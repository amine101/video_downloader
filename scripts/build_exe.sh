#!/usr/bin/env bash
# Convenience wrapper to build the Video Downloader executable with Python script
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT_DIR=$(dirname "$SCRIPT_DIR")
cd "$ROOT_DIR"

# Prefer python3, fall back to python
PY=python3
if ! command -v "$PY" >/dev/null 2>&1; then
	PY=python
fi
if ! command -v "$PY" >/dev/null 2>&1; then
	echo "Python not found. Please install Python 3 and try again."
	exit 1
fi

check_deps=false
install_deps=false

# parse args for our flags and pass through
for arg in "$@"; do
	case "$arg" in
		--check-deps)
			check_deps=true
			;;
		--install-deps)
			install_deps=true
			;;
	esac
done

if [ "$check_deps" = true ] || [ "$install_deps" = true ]; then
	if [ "$install_deps" = true ]; then
		echo "Installing requirements from requirements.txt..."
		"$PY" -m pip install -r requirements.txt
	else
		echo "Checking requirements against requirements.txt (no changes will be made)."
		"$PY" scripts/build_exe.py --check-deps
	fi
fi

"$PY" scripts/build_exe.py "$@"

echo "Build script completed. See dist/ for output."
