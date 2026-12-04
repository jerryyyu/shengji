"""Run the UDV collector from the verified guest bundle."""

from pathlib import Path
import sys


def main(runtime=Path("/app/server")):
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root / "dev/s171"), str(root / "dev/s170"), str(runtime),
                    str(root / "server"), str(root)]

    from shengji import releases
    from shengji.eval import served_config
    import rt5_udv_room

    releases.RELEASES_DIR = root / "server/releases"
    served_config.FLY_TOML = root / "fly.toml"
    rt5_udv_room.main()


if __name__ == "__main__":
    main()
