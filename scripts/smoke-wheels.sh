#!/usr/bin/env bash
# smoke-wheels.sh DIST_DIR [PACKAGE...] — install-test built wheels in clean environments.
#   uni-plat-kit          uvx --from <cli wheel> --with <core wheel>: `uni-plat-kit --help`, `upk --help`, `--version`
#   uni-plat-kit-core     import uni_plat_kit_core from its wheel in a clean venv (no other packages installed)
#   uni-plat-kit-testing  a scratch project with only the core + testing wheels (+ pytest) runs `pytest -p uni_plat_kit_testing`
# With no PACKAGE, all three run. Needs uv. Used by CI, the release workflow and CONTRIBUTING.md.
set -euo pipefail
dist="$(cd "${1:?usage: smoke-wheels.sh DIST_DIR [PACKAGE...]}" && pwd)"; shift
pkgs=("$@"); [[ ${#pkgs[@]} -gt 0 ]] || pkgs=(uni-plat-kit-core uni-plat-kit-testing uni-plat-kit)
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
export UV_NO_CONFIG=1 UV_CACHE_DIR="${UV_CACHE_DIR:-$work/uv-cache}"

one() {  # one <dist-name>: the single wheel for it
  local w=("$dist/$1"-[0-9]*-py3-none-any.whl)
  [[ ${#w[@]} -eq 1 && -f "${w[0]}" ]] || { echo "smoke: expected one $1 wheel in $dist" >&2; exit 1; }
  printf '%s' "${w[0]}"
}

for pkg in "${pkgs[@]}"; do
  case "$pkg" in
    uni-plat-kit)
      cli="$(one uni_plat_kit)"; core="$(one uni_plat_kit_core)"
      for prog in uni-plat-kit upk; do
        uvx --isolated --from "$cli" --with "$core" "$prog" --help >"$work/help.txt"
        grep -q "Universal Platform Kit" "$work/help.txt" || { echo "smoke: $prog --help lacks the banner" >&2; exit 1; }
      done
      uvx --isolated --from "$cli" --with "$core" upk --version
      ;;
    uni-plat-kit-core)
      core="$(one uni_plat_kit_core)"
      uv venv -q "$work/core-venv"
      uv pip install -q --python "$work/core-venv/bin/python" "$core"
      "$work/core-venv/bin/python" -I - <<'PY'
import importlib.metadata as md
import uni_plat_kit_core
from uni_plat_kit_core import platforms, privilege, run
installed = sorted(d.metadata["Name"] for d in md.distributions())
assert installed == ["uni-plat-kit-core"], f"core pulled in other packages: {installed}"
assert uni_plat_kit_core.__version__ == md.version("uni-plat-kit-core")
print("core", uni_plat_kit_core.__version__, "on", platforms.current_key(), "root" if privilege.is_root() else "user", run.Ctx.__name__)
PY
      ;;
    uni-plat-kit-testing)
      core="$(one uni_plat_kit_core)"; testing="$(one uni_plat_kit_testing)"
      proj="$work/scratch"; mkdir -p "$proj/tests/arch/riscv64_plan9" "$proj/tests/os/plan9"
      printf 'raise ImportError("must not be imported off its platform")\n' >"$proj/tests/arch/riscv64_plan9/test_other_arch.py"
      printf 'raise ImportError("must not be imported off its platform")\n' >"$proj/tests/os/plan9/test_other_os.py"
      cat >"$proj/tests/test_scratch.py" <<'PY'
import pytest
from uni_plat_kit_core import platforms
from uni_plat_kit_core.run import Ctx


@pytest.mark.platform("riscv64_plan9")
def test_skipped():
    raise AssertionError("must be skipped")


def test_fixtures(command_recorder, fake_sudo_user, fake_platform):
    fake_platform("x86_64_linux")
    assert platforms.is_linux()
    Ctx(quiet=True).mut(["diskutil", "apfs", "addVolume", "disk3", "APFS", "x"], root=True)
    assert command_recorder.ran("diskutil", "apfs", "addVolume")
PY
      uv venv -q "$proj/.venv"
      uv pip install -q --python "$proj/.venv/bin/python" "$core" "$testing"
      (cd "$proj" && PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -p uni_plat_kit_testing \
        --strict-markers -p no:cacheprovider -rs -q tests | tee "$work/scratch.txt")
      grep -q "1 passed, 3 skipped" "$work/scratch.txt" || { echo "smoke: scratch project outcome is wrong" >&2; exit 1; }
      grep -q "not imported, reported as skipped" "$work/scratch.txt" || { echo "smoke: folder-convention summary missing" >&2; exit 1; }
      # Auto-loading through the pytest11 entry point (no -p) must give the same result.
      (cd "$proj" && .venv/bin/python -m pytest --strict-markers -p no:cacheprovider -q tests) | grep -q "1 passed, 3 skipped"
      ;;
    *) echo "smoke: unknown package $pkg" >&2; exit 2 ;;
  esac
  echo "smoke: $pkg ok"
done
