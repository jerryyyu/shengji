# cython: language_level=3, boundscheck=False, wraparound=False, cdivision=True, initializedcheck=False
"""Compiled exact-endgame solver: the reference search on per-world bitmasks.

Same search as ``endgame._ExactSolver`` (child order, alpha-beta windows,
exact/bound transposition tables, node cap), so values, node counts and
cache-hit counts are identical.  ``endgame_compact`` owns backend selection
and the pure-Python fallback; policy code never imports this module.

State
-----
Each seat's cards live in at most ``MAXSLOT`` *slots* (one per physical card
the session has seen in that seat).  Copies of one code in one seat are kept
canonical: a hand holding ``r`` copies holds that code's first ``r`` slots,
and playing a copy removes the highest one.  A hand (or a play) is then a
``uint8`` mask, and mask equality is multiset equality -- exactly the
reference ``_state_key``'s sorted-tuple equality.  The transposition key is
``(hands, turn, leader, #plays | attacker points, plays)`` in two ``uint64``.

Rules
-----
Every fact that depends on the trump context -- effective suit and level per
code, decomposition into components, shape, ``top_level``,
``max_pair_run``, tractor runs, ``matching_trick_top`` -- is computed by the
engine's own functions, once per card multiset per ``Ordering`` (so shared by
every world of a decision), and stored as plain integers.  The control flow
of ``legal.validate_follow``, ``legal.validate_lead`` (the throw penalty) and
``Round._resolve_trick`` / ``legal.beats`` is replayed over those integers.
``tests/test_endgame_compact.py`` checks the whole solver against the
reference on real and generated positions under both engines.
"""

from libc.stdint cimport int8_t, int16_t, int32_t, uint8_t, uint32_t, uint64_t
from libc.stdlib cimport calloc, free, malloc
from libc.string cimport memmove, memset

cdef extern from *:
    int __builtin_ctzll(unsigned long long) nogil
    int __builtin_popcountll(unsigned long long) nogil

import threading
import weakref

from shengji.engine import combos as _combos, legal as _legal
from shengji.engine.cards import TRUMP, Ordering, make_deck, points as _card_points
from shengji.engine.round import KITTY_MULTIPLIER

cdef enum:
    MAXSLOT = 8
    NMASK = 256
    NCODE = 54
    MAXK = 5            # tractor pair lengths tracked: 2..MAXK-1
    MAXCOMP = 8
    MAXSHAPE = 16
    NONE_EFF = -1
    TRUMP_EFF = 4
    MAXMOVES = 256
    NO_WINNER = 4

cdef enum:
    NEG = -1000000000
    POS = 1000000000
    RAISED = -2147483647   # exception sentinel for cdef int returns

#: largest hand (cards per seat) the slot masks can hold
MAX_HAND = MAXSLOT

#: level-mode search options (``FastWorld(level_opts=...)``); none changes a
#: value, only which equivalent moves and states are searched, in what order
#: and with which bounds (``tests/test_endgame_level.py`` checks each against
#: the reference minimax)
cdef enum:
    L_EQV = 1            # one move per class of interchangeable single cards
    L_FGEN = 2           # follows enumerated from the led suit's holding only
    L_ETC = 4            # enhanced transposition cutoff (children's table bounds)
    L_KIT = 8            # kitty bonus bounded by the longest one-suit holding
    L_CANON = 16         # trick-start table keys canonical under single-card swaps
    L_GUESS = 32         # root tests start at the previous root's level (same world)
    L_FSN = 64           # root tests narrow the interval by their fail-soft bounds
    L_ORDER = 128        # sure leads first; in a trick, the lowest card first
    L_NOLASTTT = 256     # no table at a trick's last two plays (their hits do not pay)
    L_CASH = 512         # trick starts bounded by the leader's unbeatable cards

#: what ``_follow_one`` gives together
cdef enum:
    L_ONE = L_EQV | L_FGEN | L_ORDER

LEVEL_EQV = L_EQV
LEVEL_FGEN = L_FGEN
LEVEL_ETC = L_ETC
LEVEL_KIT = L_KIT
LEVEL_CANON = L_CANON
LEVEL_GUESS = L_GUESS
LEVEL_FSN = L_FSN
LEVEL_ORDER = L_ORDER
LEVEL_NOLASTTT = L_NOLASTTT
LEVEL_CASH = L_CASH
#: every option but ETC, whose saved nodes cost more than they save
LEVEL_DEFAULT = (L_EQV | L_FGEN | L_KIT | L_CANON | L_GUESS | L_FSN | L_ORDER
                 | L_NOLASTTT | L_CASH)
#: the first level solver's search (#1028 head 7f8b6b95), for comparisons
LEVEL_LEGACY = 0

#: global code ids: sorted codes, so id order is string order (as fast.ID2CODE)
ID2CODE = sorted(set(make_deck()))
CODE2ID = {c: i for i, c in enumerate(ID2CODE)}
_EFF_ID = {"S": 0, "H": 1, "C": 2, "D": 3, TRUMP: TRUMP_EFF}


class SlotCapacityExceeded(Exception):
    """A seat needs more than ``MAX_HAND`` distinct physical card slots."""


cdef struct MS:
    # facts about one card multiset
    int eff              # uniform effective suit id, or NONE_EFF
    int size
    int pts
    int pair_count
    int max_level        # highest level (uniform sets), NEG if empty
    int max_pair_level   # highest level of a code held twice, NEG if none
    # decomposition (uniform, non-empty sets)
    int n_comp
    int n_pairs
    int top_level
    int max_pair_run
    int single_tractor_k  # pair_len of a lone tractor component, else 0
    int shape_id
    int trac_top[MAXK]   # highest find_tractor_runs top for k pairs, NEG if none
    int comp_pair_len[MAXCOMP]
    int comp_top[MAXCOMP]
    int comp_ncards[MAXCOMP]
    uint8_t comp_codes[MAXCOMP][MAXSLOT]
    int32_t match[MAXSHAPE]   # matching_trick_top + 2; 1 = None; 0 = unknown
    uint64_t lo               # the multiset's 2-bit code counts
    uint64_t hi


cdef struct MSKey:
    uint64_t lo
    uint64_t hi
    int32_t idx          # -1 = empty slot


cdef inline int _popc(int x) noexcept nogil:
    return __builtin_popcountll(x)


cdef inline int _low_bit(int x) noexcept nogil:
    return __builtin_ctzll(x)


cdef inline uint64_t _mix(uint64_t a, uint64_t b) noexcept nogil:
    cdef uint64_t h = a * <uint64_t>0x9E3779B97F4A7C15ULL
    h ^= b + <uint64_t>0x632BE59BD9B4E019ULL + (h << 6) + (h >> 2)
    h ^= h >> 31
    h *= <uint64_t>0xBF58476D1CE4E5B9ULL
    h ^= h >> 29
    return h


cdef class Tables:
    """Rule facts for one trump context, shared by every world on it.

    Rule calls use a PRIVATE ``Ordering`` built from the round's trump suit and
    rank (an ``Ordering`` is a pure function of those two).  The table must
    never reference the round's own ``Ordering``: ``_TABLES`` holds tables
    weakly keyed by it, and a value that owned its key would keep both alive
    for the life of the process.
    """
    cdef object ordering         # private: Ordering(trump_suit, trump_rank)
    cdef object binding
    cdef int level[NCODE]
    cdef int eff[NCODE]
    cdef int pts[NCODE]
    # one bit per (effective suit, level), suits apart and levels ascending in each;
    # ``above``: the higher levels of a code's suit
    cdef uint64_t rank_bit[NCODE]
    cdef uint64_t above[NCODE]
    cdef uint64_t trump_bits
    cdef MS** chunks             # stable addresses: records never move
    cdef int n_ms, n_chunks, cap_chunks
    cdef MSKey* keys             # open-addressing (lo, hi) -> record index
    cdef uint64_t key_cap
    cdef dict shapes             # shape tuple -> id
    cdef list shape_list         # id -> shape tuple
    cdef dict match_overflow     # (record, shape id >= MAXSHAPE) -> top
    cdef object lock             # serialises inserts (see ``_insert``)
    cdef object __weakref__      # lets tests watch a table being freed

    def __cinit__(self, ordering):
        cdef int i
        self.chunks = NULL
        self.keys = NULL
        self.binding = (ordering.trump_suit, ordering.trump_rank)
        self.ordering = Ordering(ordering.trump_suit, ordering.trump_rank)
        for i in range(NCODE):
            code = ID2CODE[i]
            self.level[i] = self.ordering.level(code)
            self.eff[i] = _EFF_ID[self.ordering.eff_suit(code)]
            self.pts[i] = _card_points(code)
        ranks = sorted({(self.eff[i], self.level[i]) for i in range(NCODE)})
        self.trump_bits = 0
        for i in range(NCODE):
            at = ranks.index((self.eff[i], self.level[i]))
            self.rank_bit[i] = (<uint64_t>1) << <int>at
            self.above[i] = 0
            for j, (suit, level) in enumerate(ranks):
                if suit == self.eff[i] and level > self.level[i]:
                    self.above[i] |= (<uint64_t>1) << <int>j
            if self.eff[i] == TRUMP_EFF:
                self.trump_bits |= self.rank_bit[i]
        self.n_ms = 0
        self.n_chunks = 0
        self.cap_chunks = 64
        self.chunks = <MS**>calloc(self.cap_chunks, sizeof(MS*))
        self.key_cap = 1024
        self.keys = <MSKey*>malloc(self.key_cap * sizeof(MSKey))
        if self.chunks == NULL or self.keys == NULL:
            raise MemoryError()
        for i in range(<int>self.key_cap):
            self.keys[i].idx = -1
        self.shapes = {}
        self.shape_list = []
        self.match_overflow = {}
        self.lock = threading.Lock()

    def __dealloc__(self):
        cdef int i
        if self.chunks != NULL:
            for i in range(self.n_chunks):
                free(self.chunks[i])
            free(self.chunks)
        free(self.keys)

    cdef inline MS* at(self, int i) noexcept:
        return &self.chunks[i >> 8][i & 255]

    @property
    def records(self):
        """Card multisets with computed rule facts (tests: sharing)."""
        return self.n_ms

    cdef int shape_id(self, shape) except -1:
        got = self.shapes.get(shape)
        if got is None:
            got = len(self.shape_list)
            self.shapes[shape] = got
            self.shape_list.append(shape)
        return got

    cdef inline int _probe(self, uint64_t lo, uint64_t hi, uint64_t* slot) noexcept:
        cdef uint64_t mask = self.key_cap - 1
        cdef uint64_t i = _mix(lo, hi) & mask
        while True:
            if self.keys[i].idx < 0:
                slot[0] = i
                return -1
            if self.keys[i].lo == lo and self.keys[i].hi == hi:
                return self.keys[i].idx
            i = (i + 1) & mask

    cdef inline int find(self, uint64_t lo, uint64_t hi) except -2:
        """Record index of the multiset with 2-bit code counts (lo, hi)."""
        cdef uint64_t slot
        cdef int idx = self._probe(lo, hi, &slot)
        if idx >= 0:
            return idx
        return self._insert(lo, hi)

    cdef int _insert(self, uint64_t lo, uint64_t hi) except -2:
        """Build and file one record.  Lock-free readers are safe: the key
        table only changes here, in C, with the GIL held; ``_build`` runs
        engine Python code, so a second thread could get here meanwhile --
        the lock serialises inserts and the probe is redone under it."""
        with self.lock:
            return self._insert_locked(lo, hi)

    cdef int _insert_locked(self, uint64_t lo, uint64_t hi) except -2:
        cdef int c, k, idx
        cdef uint64_t at
        idx = self._probe(lo, hi, &at)
        if idx >= 0:
            return idx
        ids = []
        for c in range(NCODE):
            if c < 32:
                k = (lo >> (2 * c)) & 3
            else:
                k = (hi >> (2 * (c - 32))) & 3
            for _ in range(k):
                ids.append(c)
        idx = self._build(ids)
        self.at(idx).lo = lo
        self.at(idx).hi = hi
        self._probe(lo, hi, &at)   # unchanged under the lock; kept explicit
        self.keys[at].lo = lo
        self.keys[at].hi = hi
        self.keys[at].idx = idx
        if <uint64_t>(self.n_ms * 2) > self.key_cap:
            self._grow_keys()
        return idx

    cdef int _grow_keys(self) except -1:
        cdef MSKey* old = self.keys
        cdef uint64_t old_cap = self.key_cap, i, j, mask
        cdef MSKey* fresh = <MSKey*>malloc(2 * old_cap * sizeof(MSKey))
        if fresh == NULL:
            raise MemoryError()
        for i in range(2 * old_cap):
            fresh[i].idx = -1
        mask = 2 * old_cap - 1
        for i in range(old_cap):
            if old[i].idx >= 0:
                j = _mix(old[i].lo, old[i].hi) & mask
                while fresh[j].idx >= 0:
                    j = (j + 1) & mask
                fresh[j] = old[i]
        self.keys = fresh
        self.key_cap = 2 * old_cap
        free(old)
        return 0

    cdef int _build(self, list ids) except -1:
        """Compute one record with the engine's functions (``ids`` sorted)."""
        cdef MS* m
        cdef int i, j, c, n, k, lv
        cdef MS** grown
        if (self.n_ms >> 8) == self.n_chunks:
            if self.n_chunks == self.cap_chunks:
                grown = <MS**>calloc(2 * self.cap_chunks, sizeof(MS*))
                if grown == NULL:
                    raise MemoryError()
                for i in range(self.n_chunks):
                    grown[i] = self.chunks[i]
                free(self.chunks)
                self.chunks = grown
                self.cap_chunks *= 2
            self.chunks[self.n_chunks] = <MS*>malloc(256 * sizeof(MS))
            if self.chunks[self.n_chunks] == NULL:
                raise MemoryError()
            self.n_chunks += 1
        m = self.at(self.n_ms)
        memset(m, 0, sizeof(MS))
        n = len(ids)
        m.size = n
        m.max_level = NEG
        m.max_pair_level = NEG
        for k in range(MAXK):
            m.trac_top[k] = NEG
        counts = {}
        for c in ids:
            m.pts += self.pts[c]
            counts[c] = counts.get(c, 0) + 1
        for c, k in counts.items():
            m.pair_count += k // 2
        if n == 0:
            m.eff = NONE_EFF
        else:
            m.eff = self.eff[<int>ids[0]]
            for c in ids:
                if self.eff[c] != m.eff:
                    m.eff = NONE_EFF
                    break
        if m.eff != NONE_EFF:
            for c, k in counts.items():
                lv = self.level[c]
                if lv > m.max_level:
                    m.max_level = lv
                if k >= 2 and lv > m.max_pair_level:
                    m.max_pair_level = lv
            ordering = self.ordering
            cards = [ID2CODE[c] for c in ids]
            dec = _combos.decompose(cards, ordering)
            comps = dec.components
            if len(comps) > MAXCOMP:
                raise ValueError("compact exact solver: too many components")
            m.n_comp = len(comps)
            m.n_pairs = dec.n_pairs
            m.top_level = dec.top_level()
            m.max_pair_run = dec.max_pair_run()
            m.single_tractor_k = (comps[0].pair_len
                                  if len(comps) == 1 and comps[0].kind == "tractor"
                                  else 0)
            m.shape_id = self.shape_id(dec.shape())
            for i in range(m.n_comp):
                comp = comps[i]
                m.comp_pair_len[i] = comp.pair_len
                m.comp_top[i] = comp.top
                if len(comp.cards) > MAXSLOT:
                    raise ValueError("compact exact solver: component too large")
                m.comp_ncards[i] = len(comp.cards)
                for j in range(len(comp.cards)):
                    m.comp_codes[i][j] = CODE2ID[comp.cards[j]]
            for k in range(2, MAXK):
                if 2 * k > n:
                    break
                for r in _combos.find_tractor_runs(cards, ordering, k):
                    lv = ordering.level(r[len(r) - 1])
                    if lv > m.trac_top[k]:
                        m.trac_top[k] = lv
        self.n_ms += 1
        return self.n_ms - 1

    cdef int match_top(self, int idx, int shape_id) except RAISED:
        """``matching_trick_top(P, shape)`` for record ``idx``;
        NEG for None."""
        cdef MS* m = self.at(idx)
        cdef int top
        if shape_id < MAXSHAPE and m.match[shape_id] != 0:
            return NEG if m.match[shape_id] == 1 else m.match[shape_id] - 2
        key = (idx, shape_id)
        if shape_id >= MAXSHAPE and key in self.match_overflow:
            return self.match_overflow[key]
        cards = self._codes(m.lo, m.hi)
        decisive = _legal.matching_trick_top(cards, self.ordering, self.shape_list[shape_id])
        top = NEG if decisive is None else decisive
        m = self.at(idx)
        if shape_id < MAXSHAPE:
            m.match[shape_id] = 1 if top == NEG else top + 2
        else:
            self.match_overflow[key] = top
        return top

    cdef list _codes(self, uint64_t lo, uint64_t hi):
        cdef int c, k
        out = []
        for c in range(NCODE):
            k = <int>((lo >> (2 * c)) & 3) if c < 32 else <int>((hi >> (2 * (c - 32))) & 3)
            for _ in range(k):
                out.append(ID2CODE[c])
        return out


#: round ``Ordering`` -> its Tables, for exactly as long as that Ordering lives
#: (every world of one decision shares the root's Ordering object)
_TABLES = weakref.WeakKeyDictionary()


cdef Tables tables_for(ordering):
    if type(ordering) is not Ordering:
        raise TypeError("compact exact solver needs an engine Ordering")
    got = _TABLES.get(ordering)
    if got is None or (<Tables>got).binding != (ordering.trump_suit, ordering.trump_rank):
        got = Tables(ordering)
        _TABLES[ordering] = got
    return <Tables>got


cdef struct Entry:
    uint64_t k1
    uint64_t k2
    int32_t exact
    int32_t lower
    int32_t upper
    uint8_t flags        # 1 exact stored, 2 bounds stored, 4 slot used
    uint8_t best         # level mode: the played mask that last raised the answer


cdef struct LEnt:
    # level-mode table entry: key 0 = empty (a keyed state always holds cards)
    uint64_t key
    int16_t lo           # lower bound on attacker points still to come
    int16_t hi           # upper bound (lo == hi: exact)
    uint8_t best         # played mask that last raised the answer
    uint8_t pad[3]


cdef struct CanonEntry:
    uint64_t key
    uint64_t value


cdef struct PInfo:
    # compact facts of one (seat, mask) for the trick loop (``_pinfo``)
    int8_t ok
    int8_t eff
    int8_t size
    int8_t max_level
    int16_t pts


cdef struct TState:
    # a trick in progress: current winner, its suit and top, points so far
    int winner
    int inc_suit
    int inc_top
    int pts


cdef inline uint64_t _lkey(uint8_t* hands, int turn, int leader, uint8_t* plays,
                           int nplays) noexcept nogil:
    cdef uint64_t k = (<uint64_t>hands[0] | (<uint64_t>hands[1] << 8)
                       | (<uint64_t>hands[2] << 16) | (<uint64_t>hands[3] << 24)
                       | (<uint64_t>turn << 56) | (<uint64_t>leader << 58)
                       | (<uint64_t>nplays << 60))
    if nplays > 0:
        k |= <uint64_t>plays[0] << 32
    if nplays > 1:
        k |= <uint64_t>plays[1] << 40
    if nplays > 2:
        k |= <uint64_t>plays[2] << 48
    return k


cdef class FastWorld:
    """One world's exact solver (``endgame_compact.CompactWorldSession``)."""
    cdef CanonEntry canon_cache[16384]
    cdef public bint canon_bypass
    cdef public long canon_hits
    cdef public long canon_misses
    cdef Tables T
    cdef public long nodes
    cdef public long cache_hits
    cdef long max_nodes
    cdef bint alpha_beta
    cdef readonly bint level          # level mode (``solve_level``); see below
    cdef public long probes           # level mode: null-window tests run
    cdef int last_level               # level mode: the last root's answer (absolute), -1 none
    cdef public int opts              # level mode: LEVEL_* search options
    cdef int kitty_bonus              # kitty points x KITTY_MULTIPLIER (per lead card)
    # level mode caches per (seat, hand mask): the singles in (suit, level)
    # order and multi-copy levels (``_eqv``), and other seats' level masks
    cdef int8_t eq_n[4][NMASK]
    cdef uint8_t eq_sl[4][NMASK][MAXSLOT]
    cdef uint64_t eq_multi[4][NMASK]
    # the rank bits from the single before it to the single ``eq_sl[i]``, ends included;
    # every bit when the two can never stand for each other
    cdef uint64_t eq_span[4][NMASK][MAXSLOT]
    cdef uint64_t ranks[4][NMASK]     # rank bits of a hand mask's cards
    # Largest count of one effective suit per hand mask, or -1 if unknown.
    cdef int8_t hmsc[4][NMASK]
    # ``L_CASH``: fewest points in any k cards of a hand mask, by k (``_low_points``)
    cdef uint8_t low_ok[4][NMASK]
    cdef uint8_t low_pts[4][NMASK][MAXSLOT + 1]
    cdef PInfo pinfo[4][NMASK]
    # ``L_CANON`` groups per seat: slots of codes the seat's table holds once,
    # grouped by (effective suit, points), each group's slots in level order;
    # rebuilt when the seat's slot count changes (``_groups``)
    cdef int g_built[4]
    cdef int g_n[4]
    cdef uint8_t g_mask[4][MAXSLOT]
    cdef int8_t g_eff[4][MAXSLOT]
    cdef uint64_t g_bit[4][MAXSLOT][MAXSLOT]
    cdef int8_t g_npos[4][MAXSLOT]
    cdef uint8_t g_pos[4][MAXSLOT][MAXSLOT]
    cdef int8_t g_lvl[4][MAXSLOT][MAXSLOT]
    cdef int8_t cgen[4][NMASK]        # slot count when ``cact`` was filled, -1 never
    cdef uint8_t cact[4][NMASK]       # groups with a held and a free slot
    cdef int32_t hist[4][NMASK]       # level mode: history scores per (seat, play)
    cdef object check_budget
    cdef long budget_every
    cdef long calls
    cdef int banker_parity
    cdef int kitty_points
    cdef object exc_type          # endgame.ExactEndgameRefusal
    cdef object budget_exc        # endgame.ExactEndgameBudgetExceeded
    # slots
    cdef int n_slots[4]
    cdef int slot_code[4][MAXSLOT]
    cdef uint8_t suitmask[4][5]
    cdef int8_t slot_eff[4][MAXSLOT]      # effective suit, level and points of a slot's code
    cdef int8_t slot_lvl[4][MAXSLOT]
    cdef uint8_t slot_pts[4][MAXSLOT]
    # single-card tricks (``_follow_one``): the slots one card of a mask can be played
    # from (the top copy of each code), by code; -1 unknown
    cdef int8_t one_n[4][NMASK]
    cdef uint8_t one_sl[4][NMASK][MAXSLOT]
    # per-world caches
    cdef int32_t feat[4][NMASK]           # (seat, mask) -> record, -1 unknown
    cdef uint8_t* subs[4][NMASK]          # sorted canonical sub-multisets
    cdef int n_subs[4][NMASK]
    cdef uint8_t* leads[4][NMASK]         # those of ``subs`` in one suit: what can be led
    cdef int n_leads[4][NMASK]
    # transposition table
    cdef Entry* tt
    cdef LEnt* ltt                    # level mode table
    cdef uint64_t tt_cap
    cdef uint64_t tt_used

    def __cinit__(self):
        self.tt = NULL
        self.ltt = NULL
        memset(self.subs, 0, sizeof(self.subs))
        memset(self.leads, 0, sizeof(self.leads))

    def __init__(self, ordering, banker, buried, *, max_nodes,
                 check_budget=None, alpha_beta=False, budget_every=256,
                 exc_type, budget_exc_type, level=False, level_opts=None):
        cdef int s, m
        self.T = tables_for(ordering)
        self.level = bool(level)
        self.opts = LEVEL_DEFAULT if level_opts is None else int(level_opts)
        memset(self.eq_n, 0xff, sizeof(self.eq_n))
        memset(self.ranks, 0, sizeof(self.ranks))
        memset(self.hmsc, 0xff, sizeof(self.hmsc))
        memset(self.pinfo, 0, sizeof(self.pinfo))
        memset(self.low_ok, 0, sizeof(self.low_ok))
        memset(self.one_n, 0xff, sizeof(self.one_n))
        memset(self.g_built, 0xff, sizeof(self.g_built))
        memset(self.cgen, 0xff, sizeof(self.cgen))
        memset(self.canon_cache, 0, sizeof(self.canon_cache))
        self.canon_bypass = False
        self.canon_hits = 0
        self.canon_misses = 0
        self.last_level = -1
        memset(self.hist, 0, sizeof(self.hist))
        self.nodes = 0
        self.cache_hits = 0
        self.max_nodes = max_nodes
        self.alpha_beta = alpha_beta
        self.check_budget = check_budget
        self.budget_every = budget_every
        self.calls = 0
        self.banker_parity = banker % 2
        self.kitty_points = 0
        for c in buried:
            self.kitty_points += self.T.pts[<int>CODE2ID[c]]
        self.kitty_bonus = self.kitty_points * KITTY_MULTIPLIER
        self.exc_type = exc_type
        self.budget_exc = budget_exc_type
        memset(self.n_slots, 0, sizeof(self.n_slots))
        memset(self.suitmask, 0, sizeof(self.suitmask))
        memset(self.feat, 0xff, sizeof(self.feat))      # -1
        memset(self.n_subs, 0xff, sizeof(self.n_subs))  # -1
        memset(self.n_leads, 0xff, sizeof(self.n_leads))
        self.tt_used = 0
        if self.level:
            self.tt_cap = 1 << 13
            self.ltt = <LEnt*>calloc(self.tt_cap, sizeof(LEnt))
            if self.ltt == NULL:
                raise MemoryError()
        else:
            self.tt_cap = 256
            self.tt = <Entry*>calloc(self.tt_cap, sizeof(Entry))
            if self.tt == NULL:
                raise MemoryError()

    def __dealloc__(self):
        cdef int s, m
        free(self.tt)
        free(self.ltt)
        for s in range(4):
            for m in range(NMASK):
                free(self.subs[s][m])
                free(self.leads[s][m])

    # Slot representation.

    cdef int _slot_mask(self, int seat, int code, int first, int count) except -1:
        """Mask of slots [first, first+count) of ``code`` in ``seat``; grows."""
        cdef int i, m, seen = 0, mask = 0, need = first + count
        for i in range(self.n_slots[seat]):
            if self.slot_code[seat][i] == code:
                if first <= seen < need:
                    mask |= 1 << i
                seen += 1
        while seen < need:
            # 2-bit code counts in a record key: at most 3 copies per seat
            if self.n_slots[seat] >= MAXSLOT or seen >= 3:
                raise SlotCapacityExceeded(
                    "compact exact session: seat slot capacity exceeded")
            i = self.n_slots[seat]
            self.slot_code[seat][i] = code
            # a new slot: every mask holding it, from the mask without it
            for m in range(1 << i):
                self.ranks[seat][m | 1 << i] = self.ranks[seat][m] | self.T.rank_bit[code]
            self.slot_eff[seat][i] = self.T.eff[code]
            self.slot_lvl[seat][i] = self.T.level[code]
            self.slot_pts[seat][i] = self.T.pts[code]
            self.suitmask[seat][self.T.eff[code]] |= 1 << i
            self.n_slots[seat] += 1
            if first <= seen < need:
                mask |= 1 << i
            seen += 1
        return mask

    cdef int _import(self, object rnd, uint8_t* hands, uint8_t* plays,
                     int* turn, int* points, int* leader) except -1:
        """Read a root ``Round`` into masks (canonical slots, growing them)."""
        cdef int s, c, i, n, m
        cdef int held[4][NCODE]
        cdef int played[4][NCODE]
        cdef int seats[3]
        memset(held, 0, sizeof(held))
        memset(played, 0, sizeof(played))
        trick = rnd.trick
        n = len(trick.plays)
        if n > 3:
            raise ValueError("a complete trick cannot be a root")
        for i in range(n):
            tp = trick.plays[i]
            s = tp.seat
            if s != (trick.leader + i) % 4:
                raise ValueError("trick plays out of seat order")
            seats[i] = s
            for code in tp.cards:
                played[s][<int>CODE2ID[code]] += 1
        rh = rnd.hands
        for s in range(4):
            for code in rh[s]:
                held[s][<int>CODE2ID[code]] += 1
        for s in range(4):
            hands[s] = 0
            plays[s] = 0
        for s in range(4):
            m = 0
            for c in range(NCODE):
                if held[s][c] or played[s][c]:
                    hands[s] |= self._slot_mask(s, c, 0, held[s][c])
                    if played[s][c]:
                        m |= self._slot_mask(s, c, held[s][c], played[s][c])
            for i in range(n):
                if seats[i] == s:
                    plays[i] = m
        turn[0] = rnd.turn
        points[0] = int(rnd.attacker_points)
        leader[0] = trick.leader
        return n

    cdef tuple _codes_of(self, int seat, int mask):
        cdef int i, j, t, n = 0
        cdef int ids[MAXSLOT]
        for i in range(self.n_slots[seat]):
            if mask >> i & 1:
                ids[n] = self.slot_code[seat][i]
                n += 1
        for i in range(1, n):
            t = ids[i]
            j = i - 1
            while j >= 0 and ids[j] > t:
                ids[j + 1] = ids[j]
                j -= 1
            ids[j + 1] = t
        return tuple([ID2CODE[ids[i]] for i in range(n)])

    cdef inline int _msi(self, int seat, int mask) except -2:
        cdef int32_t i = self.feat[seat][mask]
        if i >= 0:
            return i
        return self._msi_fill(seat, mask)

    cdef int _msi_fill(self, int seat, int mask) except -2:
        cdef int32_t i
        cdef int k, c
        cdef uint64_t lo = 0, hi = 0
        for k in range(self.n_slots[seat]):
            if mask >> k & 1:
                c = self.slot_code[seat][k]
                if c < 32:
                    lo += (<uint64_t>1) << (2 * c)
                else:
                    hi += (<uint64_t>1) << (2 * (c - 32))
        i = self.T.find(lo, hi)
        self.feat[seat][mask] = i
        return i

    cdef inline MS* _ms(self, int seat, int mask) except NULL:
        return self.T.at(self._msi(seat, mask))

    cdef int _top_slot(self, int seat, int hand, int code) except -1:
        """Slot of the highest present copy of ``code`` in ``hand``."""
        cdef int i
        for i in range(self.n_slots[seat] - 1, -1, -1):
            if (hand >> i & 1) and self.slot_code[seat][i] == code:
                return i
        raise ValueError("compact exact solver: card not in hand")

    cdef int _subs(self, int seat, int hand) except -1:
        """Canonical sub-multisets of ``hand`` in the reference action order
        (by size, then by the sorted code tuple)."""
        cdef int i, j, x, t, take, total, ncodes = 0, n = 0, len_a, len_b, cmp
        cdef int codes[MAXSLOT]
        cdef int cnt[MAXSLOT]
        cdef int slots_of[MAXSLOT][MAXSLOT]
        cdef uint8_t masks[MAXMOVES]
        cdef uint8_t keys[MAXMOVES][MAXSLOT]
        cdef uint8_t sizes[MAXMOVES]
        cdef uint8_t tmpk[MAXSLOT]
        cdef uint8_t tm, ts
        cdef uint8_t* buf
        if self.n_subs[seat][hand] >= 0:
            return self.n_subs[seat][hand]
        # distinct codes ascending, each with its present slots ascending
        for i in range(self.n_slots[seat]):
            if hand >> i & 1:
                x = self.slot_code[seat][i]
                j = 0
                while j < ncodes and codes[j] != x:
                    j += 1
                if j == ncodes:
                    codes[j] = x
                    cnt[j] = 0
                    ncodes += 1
                slots_of[j][cnt[j]] = i
                cnt[j] += 1
        # sort distinct codes ascending (insertion sort, with their slot rows)
        for i in range(1, ncodes):
            j = i
            while j > 0 and codes[j - 1] > codes[j]:
                codes[j - 1], codes[j] = codes[j], codes[j - 1]
                cnt[j - 1], cnt[j] = cnt[j], cnt[j - 1]
                for t in range(MAXSLOT):
                    slots_of[j - 1][t], slots_of[j][t] = slots_of[j][t], slots_of[j - 1][t]
                j -= 1
        total = 1
        for j in range(ncodes):
            total *= cnt[j] + 1
        for x in range(1, total):
            t = x
            tm = 0
            ts = 0
            for j in range(ncodes):
                take = t % (cnt[j] + 1)
                t //= cnt[j] + 1
                for i in range(take):
                    tm |= 1 << slots_of[j][cnt[j] - 1 - i]
                    keys[n][ts] = codes[j]
                    ts += 1
            masks[n] = tm
            sizes[n] = ts
            n += 1
        # insertion sort by (size, code sequence)
        for i in range(1, n):
            tm = masks[i]
            ts = sizes[i]
            for t in range(ts):
                tmpk[t] = keys[i][t]
            j = i - 1
            while j >= 0:
                if sizes[j] != ts:
                    cmp = sizes[j] > ts
                else:
                    cmp = 0
                    for t in range(ts):
                        if keys[j][t] != tmpk[t]:
                            cmp = keys[j][t] > tmpk[t]
                            break
                if not cmp:
                    break
                masks[j + 1] = masks[j]
                sizes[j + 1] = sizes[j]
                for t in range(MAXSLOT):
                    keys[j + 1][t] = keys[j][t]
                j -= 1
            masks[j + 1] = tm
            sizes[j + 1] = ts
            for t in range(ts):
                keys[j + 1][t] = tmpk[t]
        buf = <uint8_t*>malloc(n + 1)
        if buf == NULL:
            raise MemoryError()
        for i in range(n):
            buf[i] = masks[i]
        self.subs[seat][hand] = buf
        self.n_subs[seat][hand] = n
        return n

    cdef int _leads(self, int seat, int hand) except -1:
        cdef int i, e, n = self._subs(seat, hand), count = 0
        cdef uint8_t* subs = self.subs[seat][hand]
        cdef uint8_t* buf = <uint8_t*>malloc(n + 1)
        if buf == NULL:
            raise MemoryError()
        for i in range(n):
            for e in range(5):
                if not subs[i] & ~self.suitmask[seat][e]:
                    buf[count] = subs[i]
                    count += 1
                    break
        self.leads[seat][hand] = buf
        self.n_leads[seat][hand] = count
        return count

    # Move enumeration.

    cdef int _moves(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                    int nplays, uint8_t* out_action, uint8_t* out_played) except -1:
        """``exhaustive_legal_actions`` + what ``Round.play`` records."""
        cdef int hand = hands[turn], n, i, j, o, a, nmoves = 0, beat
        cdef int need, hs, pl, top, forced, fmask, k
        cdef MS* m
        cdef MS* lead
        cdef MS* hsf
        cdef MS* om
        cdef MS* pf
        cdef uint8_t* subs
        if hand == 0:
            raise self.exc_type("acting seat has an empty hand")
        if nplays == 0:
            n = self.n_leads[turn][hand]
            if n < 0:
                n = self._leads(turn, hand)
            subs = self.leads[turn][hand]
            for i in range(n):
                a = subs[i]
                if not a & (a - 1):
                    out_action[nmoves] = a
                    out_played[nmoves] = a
                    nmoves += 1
                    continue
                m = self._ms(turn, a)
                out_action[nmoves] = a
                out_played[nmoves] = a
                if m.n_comp > 1:
                    # validate_lead: the thrower forfeits the lowest beatable
                    # component, the first one in decomposition order on ties
                    forced = -1
                    for j in range(m.n_comp):
                        pl = m.comp_pair_len[j]
                        top = m.comp_top[j]
                        beat = 0
                        for o in range(4):
                            if o == turn:
                                continue
                            om = self._ms(o, hands[o] & self.suitmask[o][m.eff])
                            if pl == 0:
                                beat = om.max_level > top
                            elif pl == 1:
                                beat = om.max_pair_level > top
                            elif pl < MAXK:
                                beat = om.trac_top[pl] > top
                            else:
                                raise ValueError("tractor longer than tracked")
                            if beat:
                                break
                        if beat and (forced < 0
                                     or pl < m.comp_pair_len[forced]
                                     or (pl == m.comp_pair_len[forced]
                                         and top < m.comp_top[forced])):
                            forced = j
                    if forced >= 0:
                        fmask = 0
                        for j in range(m.comp_ncards[forced]):
                            fmask |= 1 << self._top_slot(turn, hand & ~fmask,
                                                         m.comp_codes[forced][j])
                        out_played[nmoves] = fmask
                nmoves += 1
        else:
            n = self._subs(turn, hand)
            subs = self.subs[turn][hand]
            lead = self._ms(leader, plays[0])
            if lead.size > self._ms(turn, hand).size:
                raise self.exc_type("acting hand is shorter than the current lead")
            hs = hand & self.suitmask[turn][lead.eff]
            hsf = self._ms(turn, hs)
            k = lead.single_tractor_k
            if k >= MAXK:
                raise ValueError("tractor longer than tracked")
            for i in range(n):
                a = subs[i]
                pf = self._ms(turn, a)
                if pf.size != lead.size:
                    continue
                if hsf.size >= lead.size:
                    if a & ~hs:
                        continue                      # must follow suit
                    if lead.n_pairs:
                        need = lead.n_pairs
                        if hsf.pair_count < need:
                            need = hsf.pair_count
                        if pf.pair_count < need:
                            continue                  # must play pairs
                    if k and hsf.trac_top[k] != NEG and pf.max_pair_run < k:
                        continue                      # must play a tractor
                elif (a & hs) != hs:
                    continue                          # must play all of the suit
                out_action[nmoves] = a
                out_played[nmoves] = a
                nmoves += 1
        if nmoves == 0:
            raise self.exc_type("active state has no enumerated legal action")
        return nmoves

    cdef int _resolve(self, int leader, uint8_t* plays, int* trick_pts) except -1:
        """``Round._resolve_trick``: the winning seat; sets the trick points."""
        return self._resolve_k(leader, plays, 4, trick_pts)

    cdef int _resolve_k(self, int leader, uint8_t* plays, int k, int* trick_pts) except -1:
        """``_resolve`` over the first ``k`` plays (the current trick winner)."""
        cdef MS* lead = self._ms(leader, plays[0])
        cdef MS* p
        cdef int inc_suit = lead.eff, inc_top = lead.top_level
        cdef int winner = leader, i, seat, top, won
        cdef int pts = lead.pts
        for i in range(1, k):
            seat = (leader + i) % 4
            p = self._ms(seat, plays[i])
            pts += p.pts
            if p.eff == NONE_EFF:
                continue
            if p.size == 1 and lead.size == 1:
                top = p.max_level
            else:
                top = self.T.match_top(self._msi(seat, plays[i]), lead.shape_id)
                if top == NEG:
                    continue
            if p.eff == inc_suit:
                won = top > inc_top
            elif p.eff == TRUMP_EFF:
                won = 1
            else:
                won = 0
            if won:
                winner = seat
                inc_top = top
                inc_suit = p.eff
        trick_pts[0] = pts
        return winner

    cdef int _tprefix(self, int leader, uint8_t* plays, int k, TState* st) except -1:
        """The trick state after its first ``k`` plays (``_resolve_k``'s loop)."""
        cdef MS* lead = self._ms(leader, plays[0])
        cdef int i
        st.winner = leader
        st.inc_suit = lead.eff
        st.inc_top = lead.top_level
        st.pts = lead.pts
        for i in range(1, k):
            self._tstep(lead, (leader + i) % 4, plays[i], st)
        return 0

    cdef PInfo* _pfill(self, int seat, int mask) except NULL:
        cdef MS* m = self._ms(seat, mask)
        cdef PInfo* pi = &self.pinfo[seat][mask]
        pi.eff = m.eff
        pi.size = m.size
        pi.max_level = m.max_level if m.max_level > -128 else -128
        pi.pts = m.pts
        pi.ok = 1
        return pi

    cdef inline int _tstep(self, MS* lead, int seat, int play, TState* st) except -1:
        """``_resolve_k``'s loop body: ``seat`` plays ``play`` into ``st``."""
        cdef PInfo* p = &self.pinfo[seat][play]
        cdef int top, won
        if not p.ok:
            p = self._pfill(seat, play)
        st.pts += p.pts
        if p.eff == NONE_EFF:
            return 0
        if p.size == 1 and lead.size == 1:
            top = p.max_level
        else:
            top = self.T.match_top(self._msi(seat, play), lead.shape_id)
            if top == NEG:
                return 0
        if p.eff == st.inc_suit:
            won = top > st.inc_top
        elif p.eff == TRUMP_EFF:
            won = 1
        else:
            won = 0
        if won:
            st.winner = seat
            st.inc_top = top
            st.inc_suit = p.eff
        return 0

    # Transposition table.

    cdef inline Entry* _lookup(self, uint64_t k1, uint64_t k2) noexcept:
        cdef uint64_t mask = self.tt_cap - 1
        cdef uint64_t i = _mix(k1, k2) & mask
        cdef Entry* e
        while True:
            e = &self.tt[i]
            if e.flags == 0:
                return NULL
            if e.k1 == k1 and e.k2 == k2:
                return e
            i = (i + 1) & mask

    cdef Entry* _slot(self, uint64_t k1, uint64_t k2) except NULL:
        cdef uint64_t mask, i
        cdef Entry* e
        if (self.tt_used + 1) * 2 > self.tt_cap:
            self._grow()
        mask = self.tt_cap - 1
        i = _mix(k1, k2) & mask
        while True:
            e = &self.tt[i]
            if e.flags == 0:
                e.k1 = k1
                e.k2 = k2
                e.flags = 4
                self.tt_used += 1
                return e
            if e.k1 == k1 and e.k2 == k2:
                return e
            i = (i + 1) & mask

    cdef inline LEnt* _lprobe(self, uint64_t key) noexcept:
        cdef uint64_t mask = self.tt_cap - 1
        cdef uint64_t i = _mix(key, 0) & mask
        cdef LEnt* e
        while True:
            e = &self.ltt[i]
            if e.key == 0 or e.key == key:
                return e
            i = (i + 1) & mask

    cdef LEnt* _lslot(self, uint64_t key) except NULL:
        cdef uint64_t mask, i, j
        cdef LEnt* e
        cdef LEnt* old
        cdef LEnt* fresh
        cdef uint64_t old_cap
        if (self.tt_used + 1) * 2 > self.tt_cap:
            old = self.ltt
            old_cap = self.tt_cap
            fresh = <LEnt*>calloc(4 * old_cap, sizeof(LEnt))
            if fresh == NULL:
                raise MemoryError()
            mask = 4 * old_cap - 1
            for i in range(old_cap):
                if old[i].key:
                    j = _mix(old[i].key, 0) & mask
                    while fresh[j].key:
                        j = (j + 1) & mask
                    fresh[j] = old[i]
            self.ltt = fresh
            self.tt_cap = 4 * old_cap
            free(old)
        mask = self.tt_cap - 1
        i = _mix(key, 0) & mask
        while True:
            e = &self.ltt[i]
            if e.key == 0:
                e.key = key
                e.lo = 0
                e.hi = 32767
                e.best = 0
                self.tt_used += 1
                return e
            if e.key == key:
                return e
            i = (i + 1) & mask

    cdef int _grow(self) except -1:
        cdef Entry* old = self.tt
        cdef uint64_t old_cap = self.tt_cap, i, j, mask
        cdef Entry* fresh = <Entry*>calloc(2 * old_cap, sizeof(Entry))
        if fresh == NULL:
            raise MemoryError()
        mask = 2 * old_cap - 1
        for i in range(old_cap):
            if old[i].flags:
                j = _mix(old[i].k1, old[i].k2) & mask
                while fresh[j].flags:
                    j = (j + 1) & mask
                fresh[j] = old[i]
        self.tt = fresh
        self.tt_cap = 2 * old_cap
        free(old)
        return 0

    # Search.

    cdef int _child(self, uint8_t* hands, int turn, int points, int leader,
                    uint8_t* plays, int nplays, int played,
                    int alpha, int beta) except? RAISED:
        """``Round.play(turn, played)`` then ``value`` of the child."""
        cdef uint8_t ch[4]
        cdef uint8_t cp[4]
        cdef int winner, tpts
        ch[0] = hands[0]; ch[1] = hands[1]; ch[2] = hands[2]; ch[3] = hands[3]
        cp[0] = plays[0]; cp[1] = plays[1]; cp[2] = plays[2]; cp[3] = 0
        ch[turn] = hands[turn] & ~played
        cp[nplays] = played
        if nplays < 3:
            return self.value(ch, (turn + 1) % 4, points, leader, cp, nplays + 1,
                              alpha, beta)
        winner = self._resolve(leader, cp, &tpts)
        if winner % 2 != self.banker_parity:
            points += tpts
        if (ch[0] | ch[1] | ch[2] | ch[3]) == 0:
            if winner % 2 != self.banker_parity:
                points += (self.kitty_points * KITTY_MULTIPLIER
                           * self._ms(leader, cp[0]).size)
            return self.value(ch, -1, points, -1, cp, 0, alpha, beta)
        return self.value(ch, winner, points, winner, cp, 0, alpha, beta)

    cdef int value(self, uint8_t* hands, int turn, int points, int leader,
                   uint8_t* plays, int nplays, int alpha, int beta) except? RAISED:
        cdef uint64_t k1, k2
        cdef Entry* e
        cdef int lower = NEG, upper = POS, original_alpha = alpha
        cdef int original_beta = beta, answer, v, i, n
        cdef bint maximize
        cdef uint8_t actions[MAXMOVES]
        cdef uint8_t played[MAXMOVES]
        if self.check_budget is not None:
            if self.calls % self.budget_every == 0:
                self.check_budget()
            self.calls += 1
        if turn < 0:
            return points
        k1 = (<uint64_t>hands[0] | (<uint64_t>hands[1] << 8)
              | (<uint64_t>hands[2] << 16) | (<uint64_t>hands[3] << 24)
              | (<uint64_t>turn << 32) | (<uint64_t>leader << 34)
              | (<uint64_t>nplays << 36))
        k2 = <uint64_t>(<uint32_t>points)
        if nplays > 0:
            k2 |= <uint64_t>plays[0] << 32
        if nplays > 1:
            k2 |= <uint64_t>plays[1] << 40
        if nplays > 2:
            k2 |= <uint64_t>plays[2] << 48
        e = self._lookup(k1, k2)
        if e != NULL:
            if e.flags & 1:
                self.cache_hits += 1
                return e.exact
            if e.flags & 2:
                lower = e.lower
                upper = e.upper
        if lower >= beta or upper <= alpha:
            self.cache_hits += 1
            return lower if lower >= beta else upper
        if self.nodes >= self.max_nodes:
            raise self.budget_exc(
                f"exact endgame exceeded max_nodes={self.max_nodes}",
                nodes=self.nodes, cache_hits=self.cache_hits)
        self.nodes += 1

        n = self._moves(hands, turn, leader, plays, nplays, actions, played)
        maximize = (turn % 2) != self.banker_parity
        answer = NEG if maximize else POS
        for i in range(n):
            v = self._child(hands, turn, points, leader, plays, nplays, played[i],
                            alpha, beta)
            if maximize:
                if v > answer:
                    answer = v
            elif v < answer:
                answer = v
            if self.alpha_beta:
                if maximize:
                    if answer > alpha:
                        alpha = answer
                elif answer < beta:
                    beta = answer
                if alpha >= beta:
                    break
        # fail-high/low results are bounds, never exact values
        e = self._slot(k1, k2)
        if original_alpha < answer < original_beta:
            e.exact = answer
            e.flags |= 1
        elif answer <= original_alpha:
            e.lower = lower
            e.upper = upper if upper < answer else answer
            e.flags |= 2
        else:
            e.lower = lower if lower > answer else answer
            e.upper = upper
            e.flags |= 2
        return answer

    def solve(self, rnd):
        """``endgame._solve_root`` for a root ``Round`` -> (value, action)."""
        if self.level:
            raise ValueError("a level-mode session answers solve_level only")
        cdef uint8_t hands[4]
        cdef uint8_t plays[4]
        cdef uint8_t actions[MAXMOVES]
        cdef uint8_t played[MAXMOVES]
        cdef int turn, points, leader, nplays, n, i, best, v
        cdef bint attacker
        nplays = self._import(rnd, hands, plays, &turn, &points, &leader)
        n = self._moves(hands, turn, leader, plays, nplays, actions, played)
        attacker = (turn % 2) != self.banker_parity
        values = []
        for i in range(n):
            values.append(self._child(hands, turn, points, leader, plays, nplays,
                                      played[i], NEG, POS))
        best = max(values) if attacker else min(values)
        i = values.index(best)
        return best, self._codes_of(turn, actions[i])

    # Level mode.
    #
    # ``solve_level`` answers a coarser question than ``solve``: which interval
    # between consecutive ``cuts`` (attacker-point thresholds) holds the root's
    # minimax value.  The S18 objective is a step function of attacker points
    # (`rl.value_afterstate.signed_level_category`), so the interval is all it
    # uses.  These changes make that cheaper, none of which can change the
    # interval:
    #
    # * the table stores values relative to the points already scored, so a
    #   position reached with different scores shares one entry (every payoff
    #   is additive, so value(state, points) = points + value(state, 0));
    # * null-window tests ``value >= cut`` over the cuts, with a fail-soft
    #   bound from the points still in play (hands, current trick, the largest
    #   possible kitty bonus); ``L_GUESS`` starts them at the previous root's
    #   level and ``L_FSN`` skips cuts a test's fail-soft value already decides;
    # * ``L_EQV``: one move per class of interchangeable single cards
    #   (``_eqv``), and ``L_CANON``: trick-start table keys canonical under the
    #   same swaps (``_canon``), so equivalent states share one entry;
    # * ``L_KIT``: the kitty bonus bounded by the longest one-suit holding;
    # * move ordering: the table's best move, then in a trick the plays after
    #   which our side holds it (most points first) and, with ``L_ORDER``, the
    #   lowest card first within each group; on a lead, with ``L_ORDER``, the
    #   leads no other seat can beat or ruff first (``_lorder``);
    # * ``L_NOLASTTT``: no table entries at a trick's last play.
    #
    # Node counts therefore differ from ``solve``; values do not, up to the
    # interval (``tests/test_endgame_level.py`` checks every option against
    # the reference minimax).

    cdef int _raw_points(self, uint8_t* hands, int leader, uint8_t* plays,
                         int nplays) except? RAISED:
        """Points in held cards and the open trick, before any kitty multiplier."""
        cdef int s, i, pts = 0
        for s in range(4):
            if hands[s]:
                pts += self._ms(s, hands[s]).pts
        for i in range(nplays):
            pts += self._ms((leader + i) % 4, plays[i]).pts
        return pts

    cdef int _rem_max(self, uint8_t* hands, int leader, uint8_t* plays,
                      int nplays, int raw_points) noexcept:
        """Bound the final kitty multiplier; raw points decrease only on trick closure."""
        cdef int s, e, h, size, most = 0
        if not self.kitty_bonus:
            return raw_points
        if self.opts & L_KIT and nplays and hands[leader] == 0:
            return raw_points + self.kitty_bonus * _popc(plays[0])
        for s in range(4):
            h = hands[s]
            if self.opts & L_KIT:
                size = self.hmsc[s][h]
                if size < 0:
                    size = 0
                    for e in range(5):
                        size = max(size, _popc(h & self.suitmask[s][e]))
                    self.hmsc[s][h] = size
            else:
                size = _popc(h)
            most = max(most, size)
        return raw_points + self.kitty_bonus * most

    cdef int _lorder(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                     int nplays, uint8_t* played, int n, int hint, TState* pre,
                     uint8_t* fourth_winners) except -1:
        """Move ordering (values never depend on it): the table's best move;
        then in a trick, plays after which our side holds the trick (most
        points first) before the others (fewest points first), and with
        ``L_ORDER`` the lowest card first among those (the cheapest winner,
        the cheapest discard); on a lead, with ``L_ORDER`` the leads no other
        seat can beat or ruff (most points, then highest) before the rest
        (highest first).  History scores break the remaining ties."""
        cdef int32_t score[MAXMOVES]
        cdef int i, j, tpts, winner, low
        cdef int32_t sc
        cdef uint8_t m
        cdef TState st
        cdef MS* mm
        cdef PInfo* pi
        cdef MS* lead = self._ms(leader, plays[0]) if nplays else NULL
        cdef bint order = self.opts & L_ORDER
        for i in range(n):
            if hint and played[i] == hint:
                score[i] = 1 << 30
                if fourth_winners != NULL:
                    fourth_winners[played[i]] = NO_WINNER
                continue
            sc = self.hist[turn][played[i]]
            if nplays:
                st = pre[0]
                self._tstep(lead, turn, played[i], &st)
                winner = st.winner
                if fourth_winners != NULL:
                    fourth_winners[played[i]] = winner
                pi = &self.pinfo[turn][played[i]]       # filled by _tstep
                tpts = st.pts if nplays == 3 else pi.pts
                if order:
                    low = 31 - pi.max_level if pi.eff != NONE_EFF else 0
                    sc = (low << 11) + (sc >> 20)
                else:
                    sc = sc >> 8
                if (winner % 2) == (turn % 2):
                    sc += (1 << 28) + (tpts << 16)
                else:
                    sc += (1 << 26) - (tpts << 16)
            else:
                mm = self._ms(turn, played[i])
                if order and self._sure_lead(hands, turn, played[i]):
                    sc = ((1 << 27) + ((mm.pts if mm.pts < 63 else 63) << 21)
                          + (mm.top_level << 15) + (sc >> 12))
                else:
                    sc = (mm.top_level << 20) + (sc >> 8)
            score[i] = sc
        for i in range(1, n):
            m = played[i]
            sc = score[i]
            j = i - 1
            while j >= 0 and score[j] < sc:
                played[j + 1] = played[j]
                score[j + 1] = score[j]
                j -= 1
            played[j + 1] = m
            score[j + 1] = sc
        return 0

    cdef inline int _lfinish(self, int turn, int leader, uint8_t first_play, int played,
                             TState* pre, uint8_t* fourth_winners, int* tpts) except -1:
        cdef int winner
        cdef TState st
        if fourth_winners != NULL:
            winner = fourth_winners[played]
            if winner != NO_WINNER:
                tpts[0] = pre.pts + self._ms(turn, played).pts
                return winner
        st = pre[0]
        self._tstep(self._ms(leader, first_play), turn, played, &st)
        tpts[0] = st.pts
        return st.winner

    cdef int _lchild(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                     int nplays, int played, int alpha, int beta,
                     int raw_points, TState* pre, uint8_t* fourth_winners) except? RAISED:
        """Attacker points from playing ``played`` on, relative to now
        (``pre``: the trick state before this play, unless it leads)."""
        cdef TState st
        cdef MS* lead
        cdef int x
        cdef uint8_t ch[4]
        cdef uint8_t cp[4]
        cdef int winner, tpts, gain = 0
        ch[0] = hands[0]; ch[1] = hands[1]; ch[2] = hands[2]; ch[3] = hands[3]
        cp[0] = plays[0]; cp[1] = plays[1]; cp[2] = plays[2]; cp[3] = 0
        ch[turn] = hands[turn] & ~played
        cp[nplays] = played
        if nplays < 3:
            if nplays == 0:
                lead = self._ms(turn, played)
                st.winner = turn
                st.inc_suit = lead.eff
                st.inc_top = lead.top_level
                st.pts = lead.pts
            elif played & (played - 1):
                st = pre[0]
                self._tstep(self._ms(leader, cp[0]), turn, played, &st)
            else:
                st = pre[0]
                x = _low_bit(played)
                st.pts += self.slot_pts[turn][x]
                if (self.slot_lvl[turn][x] > st.inc_top if self.slot_eff[turn][x] == st.inc_suit
                        else self.slot_eff[turn][x] == TRUMP_EFF):
                    st.winner = turn
                    st.inc_suit = self.slot_eff[turn][x]
                    st.inc_top = self.slot_lvl[turn][x]
            return self.lval(ch, (turn + 1) & 3, leader, cp, nplays + 1, alpha, beta, raw_points,
                             &st)
        winner = self._lfinish(turn, leader, cp[0], played, pre, fourth_winners, &tpts)
        if winner % 2 != self.banker_parity:
            gain = tpts
        if (ch[0] | ch[1] | ch[2] | ch[3]) == 0:
            if winner % 2 != self.banker_parity:
                gain += self.kitty_bonus * self._ms(leader, cp[0]).size
            return gain
        return gain + self.lval(ch, winner, winner, cp, 0, alpha - gain, beta - gain, raw_points - tpts,
                                NULL)

    cdef inline int _forced_terminal_single(self, uint8_t* hands, int leader,
                                            uint8_t* plays, int nplays, TState* pre) except? RAISED:
        """The value when the last trick is one card each, else NEG."""
        cdef uint8_t mask
        cdef int i, x, seat, winner, suit, top, pts
        if nplays and plays[0] & (plays[0] - 1):
            return NEG
        for i in range(4):
            mask = hands[(leader + i) & 3]
            if (mask != 0) != (i >= nplays) or mask & (mask - 1):
                return NEG
        if nplays:
            winner, suit, top, pts = pre.winner, pre.inc_suit, pre.inc_top, pre.pts
        else:
            winner, suit, top, pts = leader, -1, 0, 0
        for i in range(nplays, 4):
            seat = (leader + i) & 3
            x = _low_bit(hands[seat])
            pts += self.slot_pts[seat][x]
            if (i == 0 or self.slot_lvl[seat][x] > top if self.slot_eff[seat][x] == suit
                    else i == 0 or self.slot_eff[seat][x] == TRUMP_EFF):
                winner = seat
                suit = self.slot_eff[seat][x]
                top = self.slot_lvl[seat][x]
        if winner % 2 != self.banker_parity:
            return pts + self.kitty_bonus
        return 0

    cdef int _ones(self, int seat, int mask) noexcept:
        cdef int i, j, c, n = 0
        cdef uint8_t* sl = self.one_sl[seat][mask]
        for i in range(self.n_slots[seat]):
            if not (mask >> i & 1):
                continue
            c = self.slot_code[seat][i]
            j = n
            while j > 0 and self.slot_code[seat][sl[j - 1]] > c:
                j -= 1
            if j > 0 and self.slot_code[seat][sl[j - 1]] == c:
                sl[j - 1] = i
                continue
            memmove(sl + j + 1, sl + j, n - j)
            sl[j] = i
            n += 1
        self.one_n[seat][mask] = n
        return n

    cdef int _follow_one(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                         int nplays, int hint, TState* pre, uint8_t* played,
                         uint8_t* winners) except -1:
        """The follows to a one-card lead, one per class of interchangeable cards,
        best first: what ``_lfollow``, ``_eqv`` and ``_lorder`` give together, from
        per-slot facts. ``winners[play]`` is who holds the trick after it."""
        cdef int32_t score[MAXSLOT]
        cdef int hand = hands[turn], b, i, j, o, m, n, nsl, e, lv, lo, x, sc, w, drop = 0
        cdef int count = 0
        cdef uint64_t live = 0
        cdef uint64_t* span
        cdef uint8_t* sl
        if hand == 0:
            raise self.exc_type("acting hand is shorter than the current lead")
        b = hand & self.suitmask[turn][self.slot_eff[leader][_low_bit(plays[0])]]
        if b == 0:
            b = hand
        n = self.one_n[turn][b]
        if n < 0:
            n = self._ones(turn, b)
        if n > 1:
            nsl = self.eq_n[turn][hand]
            if nsl < 0:
                nsl = self._eqv_own(turn, hand)
            for j in range(1, 4):
                o = (turn + j) & 3
                m = hands[o]
                i = (o - leader) & 3
                if i < nplays:
                    m |= plays[i]
                live |= self.ranks[o][m]
            # the single before it, in level order, stands for a dropped one
            sl = self.eq_sl[turn][hand]
            span = self.eq_span[turn][hand]
            for i in range(1, nsl):
                if span[i] != ~<uint64_t>0 and not live & span[i]:
                    drop |= 1 << sl[i]
        sl = self.one_sl[turn][b]
        for i in range(n):
            x = sl[i]
            if drop >> x & 1:
                continue
            e = self.slot_eff[turn][x]
            lv = self.slot_lvl[turn][x]
            w = pre.winner
            if lv > pre.inc_top if e == pre.inc_suit else e == TRUMP_EFF:
                w = turn
            m = 1 << x
            winners[m] = w
            if m == hint:
                sc = 1 << 30
            else:
                sc = ((31 - lv) << 11) + (self.hist[turn][m] >> 20)
                lo = self.slot_pts[turn][x]
                if nplays == 3:
                    lo += pre.pts
                if (w ^ turn) & 1:
                    sc += (1 << 26) - (lo << 16)
                else:
                    sc += (1 << 28) + (lo << 16)
            j = count
            while j > 0 and score[j - 1] < sc:
                score[j] = score[j - 1]
                played[j] = played[j - 1]
                j -= 1
            score[j] = sc
            played[j] = m
            count += 1
        return count

    cdef inline uint8_t* _low_points(self, int seat, int mask) noexcept:
        """The fewest points any k cards of ``mask`` hold, for every k it has."""
        cdef uint8_t* low = self.low_pts[seat][mask]
        cdef int i, j, p, n = 0
        if self.low_ok[seat][mask]:
            return low
        # its cards' points, ascending, in low[1..n]; then summed
        for i in range(self.n_slots[seat]):
            if mask >> i & 1:
                p = self.T.pts[self.slot_code[seat][i]]
                j = n
                while j > 0 and low[j] > p:
                    low[j + 1] = low[j]
                    j -= 1
                low[j + 1] = p
                n += 1
        low[0] = 0
        for i in range(2, n + 1):
            low[i] += low[i - 1]
        self.low_ok[seat][mask] = 1
        return low

    cdef int _cash(self, uint8_t* hands, int turn, int* left) noexcept:
        """Points the leader's side is sure of at a trick start; ``left``: the
        leader's cards that are not sure.

        A card no other seat can beat now (no higher level in its suit and, off
        trump, no trump anywhere else) stays so as hands shrink, and a led card
        keeps a tie. So the leader can lead all its k such cards one by one and win
        every trick: each other seat gives up k cards, at least its k cheapest."""
        cdef int i, o, c, hand = hands[turn], k = 0, pts = 0
        cdef uint64_t other = (self.ranks[(turn + 1) & 3][hands[(turn + 1) & 3]]
                               | self.ranks[(turn + 2) & 3][hands[(turn + 2) & 3]]
                               | self.ranks[(turn + 3) & 3][hands[(turn + 3) & 3]])
        cdef bint ruffable = (other & self.T.trump_bits) != 0
        for i in range(self.n_slots[turn]):
            if hand >> i & 1:
                c = self.slot_code[turn][i]
                if other & self.T.above[c] or (ruffable and self.slot_eff[turn][i] != TRUMP_EFF):
                    continue
                k += 1
                pts += self.slot_pts[turn][i]
        left[0] = _popc(hand) - k
        if k:
            for o in range(4):
                if o != turn:
                    pts += self._low_points(o, hands[o])[k]
        return pts

    cdef int lval(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                  int nplays, int alpha, int beta, int raw_points, TState* pre) except? RAISED:
        """Fail-soft alpha-beta on attacker points still to come; ``pre``: the state
        of the trick its ``nplays`` plays have begun, NULL at a trick start."""
        cdef uint64_t key, lookup_capacity = self.tt_cap, slot = 0
        cdef LEnt* e
        cdef int lower = 0, upper, original_alpha = alpha
        cdef int original_beta = beta, answer, v, i, n, rem, left
        cdef int hint = 0
        cdef uint8_t best = 0
        cdef bint maximize
        cdef uint8_t actions[MAXMOVES]
        cdef uint8_t played[MAXMOVES]
        cdef uint8_t* fourth_winners = NULL
        if self.check_budget is not None:
            if self.calls % self.budget_every == 0:
                self.check_budget()
            self.calls += 1
        if beta <= 0:
            return 0
        rem = self._rem_max(hands, leader, plays, nplays, raw_points)
        if rem <= alpha:
            return rem
        upper = rem
        if nplays == 0 and self.opts & L_CASH:
            v = self._cash(hands, turn, &left)
            if (turn % 2) != self.banker_parity:
                lower = v if left else raw_points + self.kitty_bonus
                if lower >= beta:
                    return lower
            else:
                upper = rem - v if left else 0
                if upper <= alpha:
                    return upper
        cdef bint use_tt = not (nplays >= 2 and self.opts & L_NOLASTTT)
        if nplays == 0 and self.opts & L_CANON:
            key = self._ckey0(hands, turn)
        else:
            key = _lkey(hands, turn, leader, plays, nplays)
        e = NULL
        if use_tt:
            e = self._lprobe(key)
            slot = e - self.ltt
        if e != NULL and e.key:
            hint = e.best
            if e.lo == e.hi:
                self.cache_hits += 1
                return e.lo
            if e.lo > lower:
                lower = e.lo
            if e.hi < upper:
                upper = e.hi
        if lower >= beta or upper <= alpha:
            self.cache_hits += 1
            return lower if lower >= beta else upper
        if self.nodes >= self.max_nodes:
            raise self.budget_exc(
                f"exact endgame exceeded max_nodes={self.max_nodes}",
                nodes=self.nodes, cache_hits=self.cache_hits)
        self.nodes += 1
        # The fourth play already closes the trick without another search.
        if (nplays < 3 and hands[turn] and not (hands[turn] & (hands[turn] - 1))
                and turn == (leader + nplays) % 4):
            v = self._forced_terminal_single(hands, leader, plays, nplays, pre)
            if v != NEG:
                if e == NULL:
                    return v
                if not e.key:
                    if (self.tt_used + 1) * 2 > self.tt_cap:
                        e = self._lslot(key)
                    else:
                        e.key = key
                        self.tt_used += 1
                e.lo = e.hi = v
                e.best = hands[turn]
                return v
        if alpha < lower:
            alpha = lower
        if beta > upper:
            beta = upper

        if nplays and self.opts & L_ONE == L_ONE and not (plays[0] & (plays[0] - 1)):
            n = self._follow_one(hands, turn, leader, plays, nplays, hint, pre, played,
                                 actions)
            if nplays == 3:
                fourth_winners = actions
        else:
            if nplays and self.opts & L_FGEN:
                n = self._lfollow(hands, turn, leader, plays, actions, played)
            else:
                n = self._moves(hands, turn, leader, plays, nplays, actions, played)
            if n > 1 and self.opts & L_EQV:
                n = self._eqv(hands, turn, leader, plays, nplays, actions, played, n)
            if n > 1:
                # The action scratch is dead after move reduction. Key the fourth-play
                # winner by the played mask so sorting leaves it attached to its move.
                if nplays == 3:
                    fourth_winners = actions
                self._lorder(hands, turn, leader, plays, nplays, played, n, hint, pre,
                             fourth_winners)
        maximize = (turn % 2) != self.banker_parity
        if n > 1 and self.opts & L_ETC:
            v = self._etc(hands, turn, leader, plays, nplays, played, n, maximize,
                          alpha, beta, pre, fourth_winners)
            if v != RAISED:
                return v
        answer = NEG if maximize else POS
        for i in range(n):
            v = self._lchild(hands, turn, leader, plays, nplays, played[i],
                             alpha, beta, raw_points, pre, fourth_winners)
            if maximize:
                if v > answer:
                    answer = v
                    best = played[i]
                if answer > alpha:
                    alpha = answer
            else:
                if v < answer:
                    answer = v
                    best = played[i]
                if answer < beta:
                    beta = answer
            if alpha >= beta:
                left = (self._ms(turn, hands[turn]).size if hands[turn] else 0) + 1
                if self.hist[turn][played[i]] < (1 << 30):
                    self.hist[turn][played[i]] += left * left
                break
        if not use_tt:
            return answer
        # Recursion may grow the table or occupy the bucket we probed.
        e = &self.ltt[slot]
        if self.tt_cap != lookup_capacity or (e.key != key and
                (e.key != 0 or (self.tt_used + 1) * 2 > self.tt_cap)):
            e = self._lslot(key)
        elif e.key == 0:
            e.key = key
            self.tt_used += 1
        e.best = best
        if original_alpha < answer < original_beta:
            e.lo = answer
            e.hi = answer
        elif answer <= original_alpha:
            e.lo = lower
            e.hi = upper if upper < answer else answer
        else:
            e.lo = lower if lower > answer else answer
            e.hi = upper
        return answer

    def solve_level(self, rnd, cuts):
        """The root's minimax attacker points, exact up to ``cuts``: returns
        the root's points plus nothing, or the highest cut reached (module
        level-mode notes).  ``cuts``: ascending attacker-point thresholds."""
        cdef uint8_t hands[4]
        cdef uint8_t plays[4]
        cdef int turn, points, leader, nplays, rem, lo, hi, mid, c, v, guess, step
        cdef TState pre
        cdef bint up
        if not self.level:
            raise ValueError("solve_level needs a level-mode session")
        nplays = self._import(rnd, hands, plays, &turn, &points, &leader)
        if (hands[0] | hands[1] | hands[2] | hands[3]) == 0 and nplays == 0:
            return points
        cdef int raw_points = self._raw_points(hands, leader, plays, nplays)
        if nplays:
            self._tprefix(leader, plays, nplays, &pre)
        rem = self._rem_max(hands, leader, plays, nplays, raw_points)
        rel = [c - points for c in cuts if points < c <= points + rem]
        lo = 0
        hi = len(rel)
        guess = -1
        if self.opts & L_GUESS and self.last_level >= 0:
            # the answer index the previous root's level has here: test it,
            # then its neighbour on the side the test points to, then bisect
            guess = 0
            while guess < hi and rel[guess] <= self.last_level - points:
                guess += 1
        step = 0
        up = False
        while lo < hi:
            if guess >= 0 and step == 0:
                mid = min(max(guess, lo + 1), hi)
            elif guess >= 0 and step == 1:
                mid = lo + 1 if up else hi
            else:
                mid = (lo + hi + 1) // 2
            step += 1
            c = rel[mid - 1]
            v = self.lval(hands, turn, leader, plays, nplays, c - 1, c, raw_points, &pre)
            self.probes += 1
            up = v >= c
            if up:
                lo = mid
                if self.opts & L_FSN:
                    while lo < hi and rel[lo] <= v:
                        lo += 1
            else:
                hi = mid - 1
                if self.opts & L_FSN:
                    while hi > lo and rel[hi - 1] > v:
                        hi -= 1
        self.last_level = points + (rel[lo - 1] if lo else 0)
        return points + (rel[lo - 1] if lo else 0)

    def solve_points(self, rnd):
        """The root's exact minimax attacker points, by the level-mode search
        with a full window (same table and ordering as ``solve_level``)."""
        cdef uint8_t hands[4]
        cdef uint8_t plays[4]
        cdef int turn, points, leader, nplays, rem
        cdef TState pre
        if not self.level:
            raise ValueError("solve_points needs a level-mode session")
        nplays = self._import(rnd, hands, plays, &turn, &points, &leader)
        if (hands[0] | hands[1] | hands[2] | hands[3]) == 0 and nplays == 0:
            return points
        cdef int raw_points = self._raw_points(hands, leader, plays, nplays)
        if nplays:
            self._tprefix(leader, plays, nplays, &pre)
        rem = self._rem_max(hands, leader, plays, nplays, raw_points)
        return points + self.lval(hands, turn, leader, plays, nplays, -1, rem + 1, raw_points,
                                  &pre)

    cdef int _eqv_own(self, int seat, int hand) except -1:
        """Cache the singles of ``hand`` in (suit, level) order, the rank bits
        between neighbours, and the rank bits of its multi-copy cards."""
        cdef int i, j, c, cnt, x, nsl = 0
        cdef uint8_t* sl = self.eq_sl[seat][hand]
        cdef uint64_t multi = 0, hi, lo
        for i in range(self.n_slots[seat]):
            if not (hand >> i & 1):
                continue
            c = self.slot_code[seat][i]
            cnt = 0
            for j in range(self.n_slots[seat]):
                if (hand >> j & 1) and self.slot_code[seat][j] == c:
                    cnt += 1
            if cnt == 1:
                sl[nsl] = i
                nsl += 1
            else:
                multi |= self.T.rank_bit[c]
        self.eq_multi[seat][hand] = multi
        for i in range(1, nsl):
            x = sl[i]
            j = i - 1
            while j >= 0 and (self.T.rank_bit[self.slot_code[seat][sl[j]]]
                              > self.T.rank_bit[self.slot_code[seat][x]]):
                sl[j + 1] = sl[j]
                j -= 1
            sl[j + 1] = x
        for i in range(nsl):
            self.eq_span[seat][hand][i] = ~<uint64_t>0
            if i and (self.slot_eff[seat][sl[i]] == self.slot_eff[seat][sl[i - 1]]
                      and self.slot_pts[seat][sl[i]] == self.slot_pts[seat][sl[i - 1]]):
                hi = self.T.rank_bit[self.slot_code[seat][sl[i]]]
                lo = self.T.rank_bit[self.slot_code[seat][sl[i - 1]]]
                if not ((hi << 1) - lo) & multi:
                    self.eq_span[seat][hand][i] = (hi << 1) - lo
        self.eq_n[seat][hand] = nsl
        return nsl

    cdef int _classes(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                      int nplays, int* cls, int pre[][MAXSLOT + 1]) except -1:
        """The acting seat's classes of interchangeable single cards (``_eqv``):
        ``cls[k]`` the class's slot mask, ``pre[k][j]`` its lowest j members."""
        cdef int i, j, o, hand = hands[turn], m, k, nsl, ncls = 0, run
        cdef uint64_t live = 0
        cdef uint64_t* span
        cdef uint8_t* sl
        nsl = self.eq_n[turn][hand]
        if nsl < 0:
            nsl = self._eqv_own(turn, hand)
        if nsl < 2:
            return 0
        for j in range(1, 4):
            o = (turn + j) & 3
            m = hands[o]
            i = (o - leader) & 3
            if i < nplays:
                m |= plays[i]
            live |= self.ranks[o][m]
        sl = self.eq_sl[turn][hand]
        span = self.eq_span[turn][hand]
        i = 0
        while i < nsl:
            run = 1 << sl[i]
            j = i + 1
            while j < nsl and span[j] != ~<uint64_t>0 and not live & span[j]:
                run |= 1 << sl[j]
                j += 1
            if j - i >= 2:
                cls[ncls] = run
                pre[ncls][0] = 0
                for k in range(j - i):
                    pre[ncls][k + 1] = pre[ncls][k] | (1 << sl[i + k])
                ncls += 1
            i = j
        return ncls

    cdef int _eqv(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                  int nplays, uint8_t* actions, uint8_t* played, int n) except -1:
        """Keep one move per class of interchangeable cards (level mode).

        Two single cards of the acting seat are interchangeable when they
        have the same effective suit and points, the seat holds one copy of
        each, and no card of another seat (in hand or already in this trick)
        and no multi-copy card of the acting seat has a level between theirs,
        ends included.  Swapping such cards everywhere preserves every rule
        outcome (suit, order against every live card, pairs, tractors, throw
        checks, points), so a move using some of a class is worth the same as
        the move using the lowest-level members instead; only that one is kept.
        """
        cdef int cls[MAXSLOT]
        cdef int pre[MAXSLOT][MAXSLOT + 1]
        cdef int ncls, i, j, k, x, ok
        ncls = self._classes(hands, turn, leader, plays, nplays, cls, pre)
        if ncls == 0:
            return n
        j = 0
        for i in range(n):
            ok = 1
            for k in range(ncls):
                x = actions[i] & cls[k]
                if x != pre[k][_popc(x)]:
                    ok = 0
                    break
            if ok:
                actions[j] = actions[i]
                played[j] = played[i]
                j += 1
        return j

    def play_key(self, rnd, cards):
        """A key equal for two plays of the acting seat at ``rnd`` exactly
        when ``_eqv`` treats them as one move (so their children have equal
        values): the play's slot mask with each class's members replaced by
        the class's lowest ones."""
        cdef uint8_t hands[4]
        cdef uint8_t plays[4]
        cdef int turn, points, leader, nplays, m = 0, k, x, ncls
        cdef int cls[MAXSLOT]
        cdef int pre[MAXSLOT][MAXSLOT + 1]
        nplays = self._import(rnd, hands, plays, &turn, &points, &leader)
        for code in cards:
            m |= 1 << self._top_slot(turn, hands[turn] & ~m, <int>CODE2ID[code])
        ncls = self._classes(hands, turn, leader, plays, nplays, cls, pre)
        for k in range(ncls):
            x = m & cls[k]
            m = (m & ~cls[k]) | pre[k][_popc(x)]
        return m

    cdef int _lfollow(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                      uint8_t* out_action, uint8_t* out_played) except -1:
        """The legal follows of ``_moves`` (same set, any order), enumerated
        from the led-suit holding instead of every sub-multiset of the hand."""
        cdef int hand = hands[turn], need, hs, rest, short, k, i, n, a, nmoves = 0
        cdef int need_pairs
        cdef MS* lead
        cdef MS* hsf
        cdef MS* pf
        cdef uint8_t* subs
        if hand == 0:
            raise self.exc_type("acting seat has an empty hand")
        lead = self._ms(leader, plays[0])
        need = lead.size
        if need > self._ms(turn, hand).size:
            raise self.exc_type("acting hand is shorter than the current lead")
        hs = hand & self.suitmask[turn][lead.eff]
        hsf = self._ms(turn, hs)
        k = lead.single_tractor_k
        if k >= MAXK:
            raise ValueError("tractor longer than tracked")
        if hsf.size >= need:
            need_pairs = lead.n_pairs
            if hsf.pair_count < need_pairs:
                need_pairs = hsf.pair_count
            n = self._subs(turn, hs)
            subs = self.subs[turn][hs]
            for i in range(n):
                a = subs[i]
                if _popc(a) != need:
                    continue
                if need_pairs or (k and hsf.trac_top[k] != NEG):
                    pf = self._ms(turn, a)
                    if pf.pair_count < need_pairs:
                        continue
                    if k and hsf.trac_top[k] != NEG and pf.max_pair_run < k:
                        continue
                out_action[nmoves] = a
                out_played[nmoves] = a
                nmoves += 1
        else:
            rest = hand & ~hs
            short = need - hsf.size
            n = self._subs(turn, rest) if rest else 0
            subs = self.subs[turn][rest] if rest else NULL
            for i in range(n):
                a = subs[i]
                if _popc(a) != short:
                    continue
                out_action[nmoves] = a | hs
                out_played[nmoves] = a | hs
                nmoves += 1
        if nmoves == 0:
            raise self.exc_type("active state has no enumerated legal action")
        return nmoves

    cdef int _etc(self, uint8_t* hands, int turn, int leader, uint8_t* plays,
                  int nplays, uint8_t* played, int n, bint maximize,
                  int alpha, int beta, TState* pre, uint8_t* fourth_winners) except? -2147483646:
        """Enhanced transposition cutoff: a child whose stored bound already
        decides this node's window returns that bound (fail-soft); else RAISED."""
        cdef int i, gain, winner, tpts, h
        cdef uint8_t ch[4]
        cdef uint8_t cp[4]
        cdef uint64_t key
        cdef LEnt* e
        for i in range(n):
            ch[0] = hands[0]; ch[1] = hands[1]; ch[2] = hands[2]; ch[3] = hands[3]
            ch[turn] = hands[turn] & ~played[i]
            gain = 0
            if nplays < 3:
                cp[0] = plays[0]; cp[1] = plays[1]; cp[2] = plays[2]
                cp[nplays] = played[i]
                key = _lkey(ch, (turn + 1) % 4, leader, cp, nplays + 1)
            else:
                if (ch[0] | ch[1] | ch[2] | ch[3]) == 0:
                    continue
                winner = self._lfinish(turn, leader, plays[0], played[i], pre, fourth_winners, &tpts)
                if winner % 2 != self.banker_parity:
                    gain = tpts
                if self.opts & L_CANON:
                    key = self._ckey0(ch, winner)
                else:
                    key = _lkey(ch, winner, winner, cp, 0)
            e = self._lprobe(key)
            if e.key == 0:
                continue
            if maximize:
                h = e.lo
                if h + gain >= beta:
                    self.cache_hits += 1
                    return h + gain
            else:
                h = e.hi
                if h + gain <= alpha:
                    self.cache_hits += 1
                    return h + gain
        return RAISED

    cdef int _groups(self, int seat) except -1:
        """Build the ``L_CANON`` groups of ``seat`` (field comment)."""
        cdef int i, j, g, c, cnt, x, t, ng = 0
        cdef int gp[MAXSLOT]
        for i in range(self.n_slots[seat]):
            c = self.slot_code[seat][i]
            cnt = 0
            for j in range(self.n_slots[seat]):
                if self.slot_code[seat][j] == c:
                    cnt += 1
            if cnt != 1:
                continue
            g = 0
            while g < ng and not (self.g_eff[seat][g] == self.T.eff[c] and gp[g] == self.T.pts[c]):
                g += 1
            if g == ng:
                self.g_eff[seat][g] = self.T.eff[c]
                gp[g] = self.T.pts[c]
                self.g_npos[seat][g] = 0
                self.g_mask[seat][g] = 0
                ng += 1
            # insert slot i in (level, slot) order
            j = self.g_npos[seat][g]
            while j > 0 and self.g_lvl[seat][g][j - 1] > self.T.level[c]:
                self.g_pos[seat][g][j] = self.g_pos[seat][g][j - 1]
                self.g_lvl[seat][g][j] = self.g_lvl[seat][g][j - 1]
                self.g_bit[seat][g][j] = self.g_bit[seat][g][j - 1]
                j -= 1
            self.g_pos[seat][g][j] = i
            self.g_lvl[seat][g][j] = self.T.level[c]
            self.g_bit[seat][g][j] = self.T.rank_bit[c]
            self.g_npos[seat][g] += 1
            self.g_mask[seat][g] |= 1 << i
        # keep only groups with room to move a card
        j = 0
        for g in range(ng):
            if self.g_npos[seat][g] < 2:
                continue
            if j != g:
                self.g_eff[seat][j] = self.g_eff[seat][g]
                self.g_npos[seat][j] = self.g_npos[seat][g]
                self.g_mask[seat][j] = self.g_mask[seat][g]
                for t in range(self.g_npos[seat][g]):
                    self.g_pos[seat][j][t] = self.g_pos[seat][g][t]
                    self.g_lvl[seat][j][t] = self.g_lvl[seat][g][t]
                    self.g_bit[seat][j][t] = self.g_bit[seat][g][t]
            j += 1
        self.g_n[seat] = j
        self.g_built[seat] = self.n_slots[seat]
        return 0

    cdef int _canon(self, uint8_t* hands, int seat, uint64_t others) except -1:
        """``seat``'s hand with every group's held cards moved to the group's
        lowest slots of their gap (between live cards of any seat, ends
        included), at a trick start.

        A held card of a group can trade places with an unheld slot of the
        same group when no live card other than that group's held ones has a
        level between theirs, ends included: the swap keeps the card's
        effective suit, points and order against every other live card, and
        its code is one the seat's table holds once, so no pair, tractor,
        throw or follow outcome changes (``_eqv``'s argument).  Each seat's
        moves stay inside gaps bounded by the other seats' cards, so the
        moves of all seats together keep every cross-seat order as well; the
        canonical state is equivalent to the actual one, and two states with
        the same canonical hands have the same value."""
        cdef int h = hands[seat], out, g, gm, gh, i, k, newm, act
        cdef uint64_t bar
        cdef uint64_t* bit
        cdef uint8_t* pos
        if h == 0:
            return 0
        if self.g_built[seat] != self.n_slots[seat]:
            self._groups(seat)
        if self.cgen[seat][h] != self.n_slots[seat]:
            act = 0
            for g in range(self.g_n[seat]):
                gh = h & self.g_mask[seat][g]
                if gh and gh != self.g_mask[seat][g]:
                    act |= 1 << g
            self.cact[seat][h] = act
            self.cgen[seat][h] = self.n_slots[seat]
        act = self.cact[seat][h]
        if act == 0:
            return h
        out = h
        for g in range(self.g_n[seat]):
            if not (act >> g & 1):
                continue
            gm = self.g_mask[seat][g]
            gh = h & gm
            bar = others | self.ranks[seat][h & ~gh]
            bit = self.g_bit[seat][g]
            pos = self.g_pos[seat][g]
            newm = 0
            k = 0                       # the gap's lowest slot not yet filled
            for i in range(self.g_npos[seat][g]):
                if i and bar & (bit[i] - bit[i - 1]):
                    k = i               # a live card since the slot before: a new gap
                if bar & bit[i]:
                    newm |= h & (1 << pos[i])
                elif h >> pos[i] & 1:
                    newm |= 1 << pos[k]
                    k += 1
            out = (out & ~gm) | newm
        return out

    cdef inline uint64_t _ckey0(self, uint8_t* hands, int turn) except? 0:
        """The ``L_CANON`` table key of a trick-start state."""
        cdef uint64_t raw, result
        cdef CanonEntry* cached
        cdef uint8_t c[4]
        cdef uint8_t noplays[4]
        cdef uint64_t r0, r1, r2, r3
        # Slot counts bind masks to their append-only card identities.
        raw = (<uint64_t>hands[0] | (<uint64_t>hands[1] << 8)
               | (<uint64_t>hands[2] << 16) | (<uint64_t>hands[3] << 24)
               | (<uint64_t>self.n_slots[0] << 32)
               | (<uint64_t>self.n_slots[1] << 36)
               | (<uint64_t>self.n_slots[2] << 40)
               | (<uint64_t>self.n_slots[3] << 44))
        cached = &self.canon_cache[_mix(raw, 0) & 16383]
        if not self.canon_bypass and cached.key == raw:
            self.canon_hits += 1
            return cached.value | (<uint64_t>turn << 56) | (<uint64_t>turn << 58)
        self.canon_misses += 1
        r0 = self.ranks[0][hands[0]]
        r1 = self.ranks[1][hands[1]]
        r2 = self.ranks[2][hands[2]]
        r3 = self.ranks[3][hands[3]]
        c[0] = self._canon(hands, 0, r1 | r2 | r3)
        c[1] = self._canon(hands, 1, r0 | r2 | r3)
        c[2] = self._canon(hands, 2, r0 | r1 | r3)
        c[3] = self._canon(hands, 3, r0 | r1 | r2)
        result = _lkey(c, turn, turn, noplays, 0)
        cached.key = raw
        cached.value = result & <uint64_t>0xffffffff
        return result

    cdef int _sure_lead(self, uint8_t* hands, int turn, int played) except -1:
        """Ordering only: 1 when no other seat can beat the lead ``played``
        in its suit or ruff it (a void seat holding trump), else 0."""
        cdef MS* m = self._ms(turn, played)
        cdef MS* om
        cdef int o, e = m.eff, pl, top, beat
        cdef uint64_t above
        if e == NONE_EFF:
            return 0
        if not played & (played - 1):
            above = self.T.above[self.slot_code[turn][_low_bit(played)]]
            for o in range(4):
                if o != turn and (self.ranks[o][hands[o]] & above or (
                        e != TRUMP_EFF and hands[o] & self.suitmask[o][TRUMP_EFF]
                        and not hands[o] & self.suitmask[o][e])):
                    return 0
            return 1
        for o in range(4):
            if o == turn or not hands[o]:
                continue
            om = self._ms(o, hands[o] & self.suitmask[o][e])
            if om.size == 0:
                if e != TRUMP_EFF and hands[o] & self.suitmask[o][TRUMP_EFF]:
                    return 0
                continue
            if m.n_comp != 1:
                continue
            pl = m.comp_pair_len[0]
            top = m.comp_top[0]
            if pl == 0:
                beat = om.max_level > top
            elif pl == 1:
                beat = om.max_pair_level > top
            elif pl < MAXK:
                beat = om.trac_top[pl] > top
            else:
                beat = 1
            if beat:
                return 0
        return 1
