import sys

from interfaces.cli_app import run_cli
from interfaces.gui_app import run_gui


def main():
    # GUI by default, CLI if explicitly requested
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        run_cli(sys.argv[2:])
    else:
        run_gui()


if __name__ == "__main__":
    main()
