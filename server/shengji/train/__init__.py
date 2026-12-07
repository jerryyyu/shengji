"""Value/prior training data and models.

``data``       decision-record stores -> encoded, cached training blocks
               (state rebuilt with ``harvest.rebuild``, encoded with the
               production ``rl.encode``; the PRIVACY witness runs on EVERY
               cached row and refuses an encoder that reads another seat's
               hand; every row carries its canonical DEAL key, a digest of
               the dealt deck shared by every store / policy / mirror of the
               deal; missing shard caches are built in a pool of spawned
               workers, byte-identical; decoded blocks live in an LRU with a
               byte budget -- the RESIDENCY contract)
``model``      the v0 MLP: trunk 531 -> 512 -> 256, value head, per-candidate
               prior head with a ballot-masked softmax, optional auxiliary
               search-mean head (the search's own estimate of the played action)

Tier i: engine + torch only; nothing here spends LLM tokens.
"""
