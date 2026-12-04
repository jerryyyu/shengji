"""Exact RT5 A packages used by the declaration comparisons."""

RT5_A_SHA256 = {
    "UNIFIED": "d87eed7e92acc9b17ed1743a47ef282218bd10cd86e19f44c186a2e38ed8456f",
    "BELIEF": "1885595cebbb370409bbec7484e8f2690b769b26b8e9041693e72267aa89fb41",
}


def validate_pair(pair):
    keys = {f"SHENGJI_PV_{model}_{field}" for model in RT5_A_SHA256 for field in ("CKPT", "SHA256")}
    if (not isinstance(pair, dict) or pair.keys() != keys
            or any(pair[f"SHENGJI_PV_{model}_SHA256"] != digest for model, digest in RT5_A_SHA256.items())):
        raise ValueError("expected the exact RT5 A unified and belief serving packages")
    return pair
