import json
import sys

import pytest

from dev.s178 import reply_inventory as inventory


def test_capture_publishes_complete_deal_once(monkeypatch, tmp_path):
    output = tmp_path / "8.json"
    monkeypatch.setattr(sys, "argv", ["capture", "--deal-seed", "8", "--seed0", "8", "--output", str(output)])
    monkeypatch.setattr(inventory.census, "served_env", lambda inputs: {})
    monkeypatch.setattr(inventory.census, "Side", lambda env: object())
    record = {"schema": inventory.DEAL_SCHEMA, "seed": 8}

    def capture(seed, seed0, side):
        assert seed == seed0 == 8
        assert not output.exists()
        return record

    monkeypatch.setattr(inventory, "play_deal", capture)
    inventory.main()
    assert json.loads(output.read_text()) == record
    monkeypatch.setattr(inventory, "play_deal", lambda *args: pytest.fail("replayed a published deal"))
    with pytest.raises(SystemExit):
        inventory.main()
    assert json.loads(output.read_text()) == record


def test_capture_failure_preserves_concurrent_publication(monkeypatch, tmp_path):
    output = tmp_path / "8.json"
    monkeypatch.setattr(sys, "argv", ["capture", "--deal-seed", "8", "--seed0", "8", "--output", str(output)])
    monkeypatch.setattr(inventory.census, "served_env", lambda inputs: {})
    monkeypatch.setattr(inventory.census, "Side", lambda env: object())

    def capture(*args):
        output.write_bytes(b"winner")
        return {"seed": 8}

    monkeypatch.setattr(inventory, "play_deal", capture)
    with pytest.raises(FileExistsError):
        inventory.main()
    assert output.read_bytes() == b"winner"
    assert list(tmp_path.iterdir()) == [output]
