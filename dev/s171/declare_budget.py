"""Build reduced declaration budgets for an R55 comparison."""

if __package__:
    from . import declare_duel as dev
else:
    import declare_duel as dev

BUDGET_KEY = "SHENGJI_PV_VALUE_DECLARE_WORLDS"
CANDIDATE_WORLDS = 16
EXPECTED_WORLDS = {"def": dev.readout.DECLARE_WORLDS, "ex": CANDIDATE_WORLDS}


def reduced_candidate_env(arm, reference):
    """Set the smaller budget and require its own registry identity."""
    candidate = reference | {BUDGET_KEY: str(CANDIDATE_WORLDS)}
    candidate["SHENGJI_BOT"] = dev.served_config.registry_name(candidate)
    if dev.served_config.env_diff(candidate, reference) != sorted((BUDGET_KEY, "SHENGJI_BOT")):
        raise ValueError(f"{arm}: the declaration budget must have its own registry identity")
    return candidate


def side_envs(directories):
    """Construct BD and A with the same smaller ordinary pass and served R55 control."""
    defender, mappings = dev.control_env(directories)
    candidates = {
        arm: reduced_candidate_env(arm, dev.candidate_env(arm, defender, mappings))
        for arm in dev.DEV_ARMS
    }
    return defender, candidates
