"""Single-attempt C2 machine lifecycle. The release supervisor supplies bounded transport."""

import json
import math
import os
import re
import signal
import subprocess
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Any

from c2_cleanup import arm_cleanup
from c2_cli import READ_ATTEMPTS, READ_DELAY_SECONDS, UPLOAD_SECONDS, FlyCLI, elapsed, retry_read
from c2_image import R57, check_guest_inputs, verify_guest
from c2_phase import DRAWS, SEED
from c2_transfer import Transfer, Window, _payload, arm_ids, check_readout, compare
from c2_watch import check_launch_hold, guarded
from shengji.luna.benchmark_readout_receipt import run_once

# The saved W64 cohort had 1725 mid-deal calls in 1280 room-rounds.
# Three rooms at seven rounds project 1528 calls across 54 runs per arm.
PAIRS = 54
STAGE = 6
WORK_SECONDS = 24 * 3600
GUEST_SECONDS = WORK_SECONDS + 180
REGION = "iad"
# https://docs.fly.io/about/pricing — performance-1x includes 2 GB at the IAD base rate.
NANO_USD_SECOND = 12_732
CAP_NANO_USD = 3_000_000_000
USD_HOUR = NANO_USD_SECOND * 3600 / 1_000_000_000
GUEST = {"cpu_kind": "performance", "cpus": 1, "memory_mb": 2048}


@dataclass(frozen=True)
class Plan:
    token: str
    image: str
    usd_per_hour: float = USD_HOUR

    def __post_init__(self) -> None:
        if not re.fullmatch("[a-z0-9]{8,16}", self.token):
            raise ValueError("invalid run token")
        if not re.fullmatch(r"registry\.fly\.io/[a-z0-9-]+@sha256:[a-f0-9]{64}", self.image):
            raise ValueError("unbound image")
        if self.usd_per_hour != USD_HOUR:
            raise ValueError("wrong IAD compute rate")


def compute_cost(seconds: int) -> dict[str, object]:
    if type(seconds) is not int or seconds < 0:
        raise ValueError("invalid machine seconds")
    return {
        "region": REGION,
        "shape": GUEST,
        "machine_seconds_upper": seconds,
        "rate_usd_hour": USD_HOUR,
        "estimated_usd_upper": seconds * NANO_USD_SECOND / 1_000_000_000,
    }


def _names(raw: str) -> set[str]:
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError("unknown app inventory")
    names = [row.get("Name", row.get("name")) for row in rows]
    if not all(isinstance(n, str) and n for n in names):
        raise ValueError("invalid app inventory")
    return set(names)


def _scoring_sources() -> dict[str, dict[str, str]]:
    """Bind the arm decoder, workload checks, timing bars and pace report."""
    sources = {}
    for name in ("c2_transfer", "c2_busy", "c2_pace", "c2_phase", "scripts.ladder_capacity_bench"):
        path = import_module(name).__file__
        if not path:
            raise ValueError(f"missing timing scoring source: {name}")
        source = Path(path).resolve(strict=True)
        sources[name] = {"path": str(source), "sha256": sha256(source.read_bytes()).hexdigest()}
    return sources


def _binding(root: Path, policies: tuple[str, str]) -> dict[str, Any]:
    source = Path(__file__).resolve()
    return {
        "root": str(root),
        "policies": list(policies),
        "pairs": PAIRS,
        "reader": {"name": "codex", "path": str(source), "sha256": sha256(source.read_bytes()).hexdigest()},
    }


class Session:
    def __init__(self, plan: Plan, root: Path, transport: FlyCLI, *, guest: tuple[Path, str] | None = None) -> None:
        self.publisher: Callable[[], None] | None = None
        self.guest = guest
        self.plan = plan
        self.root = root
        self.app = "shengji-c2-load-" + plan.token
        if isinstance(transport, FlyCLI) and transport.app != self.app:
            raise ValueError("CLI app differs from reservation")
        self.transport = transport
        self.machine = ""
        self.started: float | None = None
        self.interrupted = 0
        self.binding: dict[str, Any] | None = None
        self.deadline = elapsed() + WORK_SECONDS
        self.reservation_pin: str | None = None

    def proposal(self, policies: tuple[str, str]) -> bytes:
        """Offline bytes for independent review. The supervisor freezes these outside the run root."""
        check_readout(self.root)
        if os.path.lexists(self.root) or not self.root.parent.is_dir():
            raise ValueError("expected fresh timing root")
        if not self.guest or not self.transport.pin:
            raise ValueError("expected pinned guest and CLI")
        binding = {**_binding(self.root, policies), "scoring": _scoring_sources()}
        return self._packet(binding)

    def _packet(self, binding: dict[str, Any]) -> bytes:
        if not self.guest:
            raise ValueError("missing timing guest")
        archive, revision = self.guest
        repo = Path(__file__).resolve().parents[2]
        controller = {}
        for name in (
            "c2_cli",
            "c2_cleanup",
            "c2_watch",
            "c2_remote",
            "c2_image",
            "shengji.luna.benchmark_readout_receipt",
        ):
            path = import_module(name).__file__
            if not path:
                raise ValueError(f"missing controller source: {name}")
            source = Path(path).resolve(strict=True)
            controller[str(source.relative_to(repo))] = sha256(source.read_bytes()).hexdigest()
        for source in [binding["reader"], *binding["scoring"].values()]:
            Path(source["path"]).relative_to(repo)
        packet = {
            "schema": "c2-timing-v3",
            "binding": binding,
            "controller": controller,
            "app": self.app,
            "image": self.plan.image,
            "archive": str(archive.resolve(strict=True)),
            "revision": revision,
            "r57_manifest": R57,
            "controller_revision": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=repo, timeout=10, text=True
            ).strip(),
            "guest_source": "Pinned timing instrumentation and R57 settings, distinct from production df5d2973",
            "scope": "Relative timing on matched IAD guests only. Production latency in EWR remains unmeasured.",
            "cli": [str(self.transport.binary), self.transport.pin],
            "compute": compute_cost(GUEST_SECONDS),
            "work_seconds": WORK_SECONDS,
            "cap_nano_usd": CAP_NANO_USD,
            "workload": {
                "order": arm_ids(self.plan.token, PAIRS),
                "read_attempts_max": READ_ATTEMPTS,
                "read_retry_delay_s": READ_DELAY_SECONDS,
                "upload_before_arms_s": UPLOAD_SECONDS,
                "rooms": 3,
                "seconds": 600,
                "warmup": 20,
                "think": 1,
                "ping_every": 0.5,
                "seed": 0,
                "ladder": False,
                "top_up": False,
            },
            "saved_ladder_off_control_calibration": json.loads(
                Path(__file__).with_name("c2_controls.json").read_bytes()
            ),
            "bar": {
                "percentile": "linear p99, queue included. Compute excludes queue for diagnostics only.",
                "stage": {"pairs": STAGE, "mid_min": 100, "per_arm_min": 10,
                          "stop": "each candidate mid >1% above 150ms and pooled >=5%, no early pass"},
                "candidate_mid_min": 1000,
                "mid_and_all_max_s": 0.150,
                "play_and_bury_max_s": "max(1.1 * baseline, baseline + 0.005)",
                "bury_power": (
                    "A PASS cannot exclude a 1.5x bury slowdown. In 800 trials on 12 control windows "
                    "at 1.5x, 25% passed, 52% were inconclusive and 23% failed. "
                    "Report the bury mean ratio and paired 95% interval with the verdict."
                ),
                "phase_rule": "PASS at or below limit. Above limit FAIL only for positive lower excess bound, else INCONCLUSIVE.",
                "bootstrap": {
                    "unit": "whole pair",
                    "seed": SEED,
                    "draws": DRAWS,
                    "lower_percentile": 5,
                    "excess": "candidate p99 minus recomputed limit",
                    "mean_ratio_interval": [2.5, 97.5],
                },
                "either_budget": "FAIL",
                "either_search_error_belief_or_short": "NOT CLEARED",
                "below_floor": "INCONCLUSIVE",
                "pace": "diagnostic",
            },
        }
        return (json.dumps(packet, sort_keys=True, indent=2) + "\n").encode()

    def record(self, name: str, data: object) -> None:
        with (self.root / name).open("x") as stream:
            json.dump(data, stream, allow_nan=False, sort_keys=True)

    def remaining(self) -> float:
        if self.interrupted:
            raise InterruptedError(f"controller signal {self.interrupted}")
        left = self.deadline - elapsed()
        check_launch_hold(self.root)
        if left <= 0:
            raise RuntimeError("controller deadline")
        return left

    def arm_remaining(self, deadline: float) -> float:
        left = min(self.remaining(), deadline - elapsed())
        if left <= 0:
            raise TimeoutError("arm deadline")
        return left

    def fly(self, *args: str) -> str:
        return self.transport(*args, timeout=min(45, self.remaining()))

    def read_inventory(self, *args: str, deadline: float | None = None) -> str:
        def read() -> str:
            left = self.remaining() if deadline is None else self.arm_remaining(deadline)
            value = self.transport(*args, timeout=min(45, left))
            if deadline is not None:
                self.arm_remaining(deadline)
            else:
                self.remaining()
            return value

        return retry_read(" ".join(args[:2]), read)

    def check_region(self) -> None:
        rows = json.loads(self.read_inventory("platform", "regions", "--json"))
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("unknown Fly region inventory")
        matches = [row for row in rows if row.get("code") == REGION]
        if len(matches) != 1 or matches[0].get("deprecated") is not False:
            raise ValueError(f"expected one active Fly region matching {REGION}")

    def inventory(self, kind: str, *, deadline: float | None = None) -> list[dict[str, Any]]:
        rows = json.loads(self.read_inventory(kind, "list", "-a", self.app, "--json", deadline=deadline))
        if not isinstance(rows, list):
            raise ValueError("unknown resource inventory")
        return rows

    def verify(self, *, deadline: float | None = None) -> dict[str, Any]:
        rows = self.inventory("machine", deadline=deadline)
        if len(rows) != 1:
            raise ValueError("expected one machine")
        row = rows[0]
        if row["name"] != self.app or not re.fullmatch("[a-f0-9]{10,24}", row["id"]):
            raise ValueError("unexpected machine identity")
        if self.machine and row["id"] != self.machine:
            raise ValueError("machine changed")
        if row["region"] != REGION or row["image_ref"]["digest"] != self.plan.image.split("@")[1]:
            raise ValueError("wrong image or region")
        config = row["config"]
        if json.dumps(config["guest"], sort_keys=True) != json.dumps(GUEST, sort_keys=True):
            raise ValueError("wrong guest shape")
        if config.get("services") or config.get("mounts"):
            raise ValueError("unexpected service or volume")
        if config.get("auto_destroy") is not True or config["restart"]["policy"] != "no":
            raise ValueError("wrong lifetime")
        if row["state"] != "started":
            raise ValueError("guest not running")
        return {
            "machine": row["id"],
            "region": row["region"],
            "image": row["image_ref"]["digest"],
            "shape": dict(config["guest"]),
        }

    def provision(self) -> None:
        if any(self.inventory(kind) for kind in ("machine", "secrets", "volumes", "ips")):
            raise ValueError("nonempty app")
        if self.publisher is not None:
            self.remaining()
            self.publisher()
            # Spawn serializes the session through the guest's bound commands.
            # The supervisor's local image publisher has finished its only job.
            self.publisher = None
            self.record("published.json", {"image": self.plan.image})
            self.remaining()
        elif isinstance(self.transport, FlyCLI):
            raise ValueError("missing timing publisher")
        self.started = elapsed()
        output = self.fly(
            "machine",
            "run",
            self.plan.image,
            "/bin/sleep",
            str(GUEST_SECONDS),
            "--app",
            self.app,
            "--name",
            self.app,
            "--region",
            REGION,
            "--vm-cpu-kind",
            "performance",
            "--vm-cpus",
            "1",
            "--vm-memory",
            "2048",
            "--rm",
            "--restart",
            "no",
            "--detach",
        )
        self.record("machine.json", {"output": output})
        rows = self.inventory("machine")
        if len(rows) != 1 or rows[0]["name"] != self.app or not re.fullmatch("[a-f0-9]{10,24}", rows[0]["id"]):
            raise ValueError("unexpected creation inventory")
        self.machine = rows[0]["id"]
        self.fly("machine", "wait", self.machine, "-a", self.app, "--state", "started", "--wait-timeout", "40s")
        self.verify()
        self.record("guest.json", {"id": self.machine, "shape": GUEST, "image": self.plan.image})

    def _cleanup_inventory(self, *, timeout: float = 30) -> set[str]:
        return _names(self.transport("apps", "list", "--org", "personal", "--json", timeout=timeout))

    def teardown(self) -> None:
        # A HOLD blocks further measurement but must never suppress cleanup.
        try:
            output = self.transport("apps", "destroy", self.app, "--yes", timeout=60)
            self.record("destroy.json", {"app": self.app, "output": output})
        except Exception as error:
            # A lost reply leaves ownership unresolved. Observe once for the
            # operator without repeating destruction or certifying the run.
            try:
                state = "present" if self.app in self._cleanup_inventory() else "absent"
            except (OSError, subprocess.SubprocessError, ValueError, AttributeError, RuntimeError) as inventory_error:
                error.add_note(f"Inventory unavailable ({type(inventory_error).__name__})")
                state = "unknown"
            error.add_note(f"Cleanup inventory for {self.app}: {state}")
            try:
                self.record("cleanup-observation.json", {"app": self.app, "state": state})
            except OSError as exc:
                error.add_note(f"Cannot save cleanup inventory: {exc}")
            raise
        # Preserve the detached watcher's separate cleanup window.
        deadline = elapsed() + 55

        def check_absence() -> set[str]:
            left = deadline - elapsed()
            if left <= 0:
                raise TimeoutError("cleanup inventory deadline")
            return self._cleanup_inventory(timeout=min(30, left))

        names = retry_read("cleanup apps list", check_absence)
        if self.app in names:
            raise RuntimeError("app still present")
        seconds = 0 if self.started is None else math.ceil(elapsed() - self.started)
        self.record(
            "teardown.json",
            {
                "absent": self.app,
                "checked_apps": len(names),
                **compute_cost(seconds),
            },
        )

    def measure(
        self,
        connect: Callable[[str, str, float], AbstractContextManager[Transfer]],
        policies: tuple[str, str],
        *,
        prepare: Callable[[], None] | None = None,
        reservation: tuple[Path, str] | None = None,
    ) -> str:
        if len(policies) != 2 or len(set(policies)) != 2 or not all(policies):
            raise ValueError("expected two policies")

        def collect(machine: str, name: str, timeout: float) -> str:
            end = elapsed() + timeout
            with connect(machine, name, timeout) as guest:
                if guest.dest.name != name:
                    raise ValueError("wrong arm connection")
                policy = policies[int(name.startswith("pooled-"))]

                return guarded(guest, self.root, policy, deadline=min(end, self.deadline), poll=self.remaining)

        check_readout(self.root)
        if isinstance(self.transport, FlyCLI):
            if reservation is None:
                raise ValueError("missing reviewed reservation")
            path, pin = reservation
            raw = _payload(path)
            if sha256(raw).hexdigest() != pin or raw != self.proposal(policies):
                raise ValueError("timing reservation differs")
            self.binding = json.loads(raw)["binding"]
            self.reservation_pin = pin
        else:
            self.binding = {**_binding(self.root, policies), "scoring": _scoring_sources()}
        try:
            return self.run(collect, prepare=prepare)
        finally:
            self.reservation_pin = None

    def run(self, collect: Callable[[str, str, float], str], *, prepare: Callable[[], None] | None = None) -> str:
        # Defer cancellation until ownership is known. Repeated signals during
        # destruction must not interrupt the bounded absence check.
        def stop(signum: int, _frame: object) -> None:
            self.interrupted = signum

        with ExitStack() as handlers:
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                old = signal.signal(sig, stop)
                handlers.callback(signal.signal, sig, old)
            return self._run(collect, prepare=prepare)

    def check_inputs(self) -> None:
        """Run the same offline image and budget checks at freeze and before provisioning."""
        self.remaining()
        if isinstance(self.transport, FlyCLI) or self.guest is not None:
            if self.guest is None:
                raise ValueError("missing OCI archive and revision")
            archive, revision = self.guest
            verify_guest(archive, self.plan.image, revision)
            check_guest_inputs(Path(__file__).resolve().parents[2], revision)
        if GUEST_SECONDS * NANO_USD_SECOND > CAP_NANO_USD:
            raise ValueError("guest lifetime exceeds compute cap")
        check_readout(self.root)

    def _preflight(self) -> None:
        self.check_inputs()
        if isinstance(self.transport, FlyCLI) and not self.reservation_pin:
            raise ValueError("missing reviewed reservation")

    def _stage(self, pins: dict[str, str], observations: list) -> tuple[str, bool]:
        assert self.binding is not None
        policies = tuple(self.binding["policies"])
        if self.binding != {**_binding(self.root, policies), "scoring": _scoring_sources()}:
            raise ValueError("stage reader changed")
        _machine_evidence({"machine": self.machine, "observations": observations}, self.plan, STAGE)
        identity = _stage_identity(self.binding, self.reservation_pin, pins, plan=self.plan)
        check_readout(self.root)
        print("Stage seals", json.dumps(identity, sort_keys=True), flush=True)
        stage = run_once(self.root / "stage", identity, lambda: compare(
            self.root, pins, token=self.plan.token, pairs=Window(STAGE, stage=True), policies=policies,
        ))
        check_readout(self.root)
        stage_pin = sha256(json.dumps(stage, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()
        _saved(self.root / "stage", identity, stage_pin)
        print("Stage", stage["action"], stage_pin, flush=True)
        return stage_pin, stage["action"] != "CONTINUE"

    def _run(self, collect: Callable[[str, str, float], str], *, prepare: Callable[[], None] | None) -> str:
        self._preflight()
        self.check_region()
        self.root.mkdir(mode=0o700)
        if self.app in _names(self.read_inventory("apps", "list", "--org", "personal", "--json")):
            raise ValueError("app already exists")
        self.record(
            "intent.json",
            {
                "app": self.app,
                "image": self.plan.image,
                "reservation_sha256": self.reservation_pin,
                "pairs": PAIRS,
                "guest_revision": self.guest[1] if self.guest else None,
                "guest_sleep_budget": compute_cost(GUEST_SECONDS),
            },
        )
        # An ambiguous create cannot establish ownership. Preserve the intent for operator reconciliation.
        created = self.fly("apps", "create", self.app, "--org", "personal")
        pins = {}
        stage_pin = None
        observations = []
        try:
            self.record("created.json", {"output": created})
            self.remaining()
            self.provision()
            if isinstance(self.transport, FlyCLI):
                # Give normal teardown its bounded destroy and inventory window first.
                arm_cleanup(self.transport, self.root, self.machine, deadline=self.deadline + 120)
            if prepare is not None:
                prepare()
            for name in arm_ids(self.plan.token, PAIRS):
                deadline = min(self.deadline, elapsed() + 810)
                before = self.verify(deadline=deadline)
                pin = collect(self.machine, name, self.arm_remaining(deadline))
                if not re.fullmatch("[a-f0-9]{64}", pin):
                    raise ValueError("missing arm seal")
                after = self.verify(deadline=deadline)
                observations.append({"arm": name, "before": before, "after": after})
                pins[name] = pin
                self.record(name + ".json", {"seal": pin, "machine": self.machine})
                if len(pins) != 2 * STAGE or not isinstance(self.transport, FlyCLI):
                    continue
                stage_pin, stop = self._stage(pins, observations)
                if stop:
                    break
        finally:
            self.teardown()
        self.remaining()
        self.record(
            "terminal.json",
            {
                "machine": self.machine,
                "pins": pins,
                "stage_sha256": stage_pin,
                "observations": observations,
                "binding": self.binding,
                "image": self.plan.image,
                "reservation_sha256": self.reservation_pin,
                "teardown": sha256((self.root / "teardown.json").read_bytes()).hexdigest(),
            },
        )
        return sha256((self.root / "terminal.json").read_bytes()).hexdigest()


def _saved(output: Path, identity: dict[str, Any], pin: str | None = None) -> dict[str, Any]:
    if output.is_symlink() or not (output / "receipt.json").is_file():
        raise ValueError("incomplete timing claim")
    receipt = json.loads(_payload(output / "receipt.json"))
    if receipt.get("status") != "complete" or receipt.get("identity") != identity:
        raise ValueError("wrong saved timing identity")
    saved = _payload(output / "result.json")
    seal = sha256(saved).hexdigest()
    if seal != receipt.get("result_sha256") or (pin is not None and seal != pin):
        raise ValueError("wrong saved timing result")
    check_readout(output.parent)
    return json.loads(saved)


def _stage_identity(binding: dict[str, Any], reservation: str | None, pins: dict[str, str], *, plan: Plan) -> dict[str, Any]:
    return {**binding, "reservation": reservation, "pins": {k: pins[k] for k in arm_ids(plan.token, STAGE)}}


def _machine_evidence(terminal: dict[str, Any], plan: Plan, pairs: int | None = None) -> dict[str, Any]:
    machine = terminal.get("machine")
    if not isinstance(machine, str) or not re.fullmatch("[a-f0-9]{10,24}", machine):
        raise ValueError("invalid machine evidence")
    guest = {"machine": machine, "region": REGION, "image": plan.image.split("@")[1], "shape": GUEST}
    expected = [{"arm": name, "before": guest, "after": guest} for name in arm_ids(plan.token, pairs or PAIRS)]
    # JSON distinguishes a boolean from a one-CPU observation.
    observed = terminal.get("observations")
    if json.dumps(observed, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("missing or inconsistent machine evidence")
    return {**observed[0]["before"], "arms_verified": len(expected)}


def _reserved_terminal(root: Path, pin: str, reservation_pin: str) -> dict[str, Any]:
    check_readout(root)
    raw = _payload(root / "terminal.json")
    if sha256(raw).hexdigest() != pin:
        raise ValueError("terminal seal differs")
    terminal = json.loads(raw)
    if not re.fullmatch("[a-f0-9]{64}", reservation_pin) or terminal.get("reservation_sha256") != reservation_pin:
        raise ValueError("wrong reviewed reservation")
    return terminal


def _check_teardown(root: Path, plan: Plan, terminal: dict[str, Any]) -> None:
    proof = _payload(root / "teardown.json")
    if terminal["image"] != plan.image or terminal["teardown"] != sha256(proof).hexdigest():
        raise ValueError("wrong image or teardown")
    teardown = json.loads(proof)
    if teardown["absent"] != "shengji-c2-load-" + plan.token:
        raise ValueError("wrong ownership")
    seconds = teardown["machine_seconds_upper"]
    expected = compute_cost(seconds)
    if (
        not seconds
        or seconds * NANO_USD_SECOND > CAP_NANO_USD
        or any(teardown.get(key) != value for key, value in expected.items())
    ):
        raise ValueError("inconsistent compute cost")


def _load_stage(root: Path, terminal: dict[str, Any], plan: Plan) -> dict[str, Any] | None:
    if PAIRS < STAGE:
        return None
    stage_id = _stage_identity(terminal["binding"], terminal["reservation_sha256"], terminal["pins"], plan=plan)
    if not re.fullmatch("[a-f0-9]{64}", str(terminal.get("stage_sha256"))):
        raise ValueError("missing stage seal")
    return _saved(root / "stage", stage_id, terminal["stage_sha256"])


def read_timing(root: Path, plan: Plan, pin: str, *, reservation_pin: str, policies: tuple[str, str]) -> dict[str, Any]:
    terminal = _reserved_terminal(root, pin, reservation_pin)
    _check_teardown(root, plan, terminal)
    binding = _binding(root, policies)
    sealed = terminal.get("binding")
    if not isinstance(sealed, dict) or sealed.keys() != binding.keys() | {"scoring"}:
        raise ValueError("missing timing scoring binding")
    binding["scoring"] = sealed["scoring"]
    if sealed != binding:
        raise ValueError("wrong timing reader or policy binding")
    identity = {**binding, "terminal_sha256": pin}
    output = root / "readout"
    if os.path.lexists(output):
        return _saved(output, identity)
    if binding["scoring"] != _scoring_sources():
        raise ValueError("timing scoring sources changed")

    stage = _load_stage(root, terminal, plan)
    pairs = STAGE if stage is not None and stage["action"] != "CONTINUE" else PAIRS
    machine = _machine_evidence(terminal, plan, pairs)

    def analyze() -> dict[str, Any]:
        check_readout(root)
        if stage is not None and stage["action"] != "CONTINUE":
            if set(terminal["pins"]) != set(arm_ids(plan.token, STAGE)):
                raise ValueError("unexpected arms after stop")
            return {"timing_verdict": stage["action"], "timing_bars_met": False, "tails": stage["tails"], "guest": machine}
        window = Window(pairs, prefix=stage["blocks"] if stage else None)
        result = compare(root, terminal["pins"], token=plan.token, pairs=window, policies=policies)
        check_readout(root)
        return {**result, "guest": machine}

    return run_once(output, identity, analyze)
