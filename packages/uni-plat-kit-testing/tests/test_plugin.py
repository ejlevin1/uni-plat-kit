"""The pytest plugin, tested with pytester: skips (never failures), folder conventions that are
not imported on a mismatch, and markers under a simulated platform.

Every inner run names its platform with --simulate-platform, so the outcome does not depend on
the machine (or on an outer --simulate-platform).
"""

from __future__ import annotations

import os
import textwrap

import pytest

BOOM = "raise ImportError('this module must not be imported on another platform')\n"


def write(pytester: pytest.Pytester, path: str, body: str) -> None:
    p = pytester.path / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body))


def test_markers_are_registered(pytester: pytest.Pytester) -> None:
    result = pytester.runpytest("--markers")
    for name in ("platform", "os_only", "arch_only", "requires_tool", "requires_root", "integration", "slow"):
        result.stdout.fnmatch_lines([f"@pytest.mark.{name}*"])


def test_all_markers_pass_strict_markers(pytester: pytest.Pytester) -> None:
    write(
        pytester,
        "test_m.py",
        """
        import pytest

        @pytest.mark.platform("arm64_darwin")
        @pytest.mark.os_only("darwin")
        @pytest.mark.arch_only("arm64")
        @pytest.mark.requires_tool("sh")
        @pytest.mark.slow
        @pytest.mark.integration
        def test_x():
            pass
        """,
    )
    result = pytester.runpytest(
        "--strict-markers", "--simulate-platform", "arm64_darwin", "--run-slow", "--run-integration"
    )
    result.assert_outcomes(passed=1)


def test_platform_marker_skips_with_reason_under_simulation(pytester: pytest.Pytester) -> None:
    write(
        pytester,
        "test_p.py",
        """
        import pytest
        from uni_plat_kit_core import platforms

        @pytest.mark.platform("arm64_darwin")
        def test_mac():
            assert False, "must not run"

        @pytest.mark.platform("x86_64_linux", "arm64_darwin")
        def test_either():
            assert platforms.current_key() == "x86_64_linux"

        def test_plain():
            assert platforms.is_linux()
        """,
    )
    result = pytester.runpytest("-rs", "--simulate-platform", "x86_64_linux")
    result.assert_outcomes(passed=2, skipped=1)
    result.stdout.fnmatch_lines(["*SKIPPED*requires arm64_darwin (this is x86_64_linux)*"])
    result.stdout.fnmatch_lines(["uni-plat-kit-testing: platform x86_64_linux (simulated)*"])


def test_os_and_arch_markers(pytester: pytest.Pytester) -> None:
    write(
        pytester,
        "test_oa.py",
        """
        import pytest

        @pytest.mark.os_only("darwin")
        def test_darwin():
            pass

        @pytest.mark.os_only("linux")
        def test_linux():
            pass

        @pytest.mark.arch_only("aarch64")
        def test_arm():
            pass

        @pytest.mark.arch_only("x86_64")
        def test_x86():
            pass
        """,
    )
    result = pytester.runpytest("-rs", "--simulate-platform", "aarch64_linux")
    result.assert_outcomes(passed=2, skipped=2)
    result.stdout.fnmatch_lines(
        ["*requires darwin (this is linux)*", "*requires x86_64 (this is arm64)*"], consecutive=False
    )


def test_requires_tool(pytester: pytest.Pytester) -> None:
    write(
        pytester,
        "test_t.py",
        """
        import pytest

        @pytest.mark.requires_tool("sh")
        def test_has_sh():
            pass

        @pytest.mark.requires_tool("sh", "uni-plat-kit-no-such-tool")
        def test_missing():
            assert False
        """,
    )
    result = pytester.runpytest("-rs")
    result.assert_outcomes(passed=1, skipped=1)
    result.stdout.fnmatch_lines(
        ["*requires sh, uni-plat-kit-no-such-tool on PATH (missing: uni-plat-kit-no-such-tool)*"]
    )


def test_integration_and_slow_are_opt_in(pytester: pytest.Pytester) -> None:
    write(
        pytester,
        "test_opt.py",
        """
        import pytest

        @pytest.mark.integration
        def test_i():
            pass

        @pytest.mark.slow
        def test_s():
            pass
        """,
    )
    result = pytester.runpytest("-rs")
    result.assert_outcomes(skipped=2)
    result.stdout.fnmatch_lines(["*run with --run-integration*"])
    pytester.runpytest("--run-integration", "--run-slow").assert_outcomes(passed=2)
    pytester.runpytest("--run-slow").assert_outcomes(passed=1, skipped=1)


def test_requires_root_marker(pytester: pytest.Pytester) -> None:
    write(
        pytester,
        "test_r.py",
        """
        import pytest

        @pytest.mark.requires_root
        def test_root():
            pass
        """,
    )
    result = pytester.runpytest("-rs")
    if os.geteuid() == 0:
        result.assert_outcomes(passed=1)
    else:
        result.assert_outcomes(skipped=1)
        result.stdout.fnmatch_lines([f"*requires root (euid {os.geteuid()})*"])


def _platform_tree(pytester: pytest.Pytester, *, mac_body: str) -> None:
    write(pytester, "tests/arch/arm64_darwin/conftest.py", mac_body)
    write(pytester, "tests/arch/arm64_darwin/test_mac.py", mac_body)
    write(pytester, "tests/arch/arm64_darwin/sub/test_deeper.py", mac_body)
    write(pytester, "tests/arch/arm64_darwin/helper.py", BOOM)  # not a test file: never even stood in for
    write(pytester, "tests/os/linux/test_linux.py", "def test_linux():\n    pass\n")
    write(pytester, "tests/test_any.py", "def test_any():\n    pass\n")


def test_mismatched_arch_dir_is_not_imported(pytester: pytest.Pytester) -> None:
    _platform_tree(pytester, mac_body=BOOM)
    result = pytester.runpytest("-rs", "--simulate-platform", "x86_64_linux")
    result.assert_outcomes(passed=2, skipped=2)  # no errors: neither modules nor conftest imported
    result.stdout.fnmatch_lines(
        [
            "*SKIPPED*tests/arch/arm64_darwin/sub/test_deeper.py*requires arm64_darwin (this is x86_64_linux)",
            "*SKIPPED*tests/arch/arm64_darwin/test_mac.py*requires arm64_darwin (this is x86_64_linux)",
        ],
        consecutive=False,
    )
    result.stdout.fnmatch_lines(
        [
            "uni-plat-kit-testing: platform x86_64_linux: not imported, reported as skipped: "
            "tests/arch/arm64_darwin (requires arm64_darwin (this is x86_64_linux))"
        ]
    )


def test_matching_arch_dir_runs_and_is_marked(pytester: pytest.Pytester) -> None:
    body = """
    import pytest

    def test_marked(request):
        assert request.node.get_closest_marker("platform").args == ("arm64_darwin",)
    """
    _platform_tree(pytester, mac_body=body)
    (pytester.path / "tests/arch/arm64_darwin/conftest.py").write_text("")
    result = pytester.runpytest("-rs", "--simulate-platform", "arm64_darwin")
    result.assert_outcomes(passed=3, skipped=1)  # tests/os/linux is the one left out
    result.stdout.fnmatch_lines(["*tests/os/linux (requires linux (this is darwin))*"])


def test_naming_a_mismatched_file_still_skips(pytester: pytest.Pytester) -> None:
    _platform_tree(pytester, mac_body=BOOM)
    # pytest itself loads the conftest.py next to a path named on the command line before any
    # plugin runs; the test module is still not imported.
    (pytester.path / "tests/arch/arm64_darwin/conftest.py").write_text("")
    result = pytester.runpytest("-rs", "--simulate-platform", "x86_64_linux", "tests/arch/arm64_darwin/test_mac.py")
    result.assert_outcomes(skipped=1)


def test_root_dir_convention(pytester: pytest.Pytester) -> None:
    write(pytester, "tests/root/test_needs_root.py", "import os\n\ndef test_r():\n    assert os.geteuid() == 0\n")
    result = pytester.runpytest("-rs")
    if os.geteuid() == 0:
        result.assert_outcomes(passed=1)
    else:
        result.assert_outcomes(skipped=1)
        result.stdout.fnmatch_lines(["*not imported, reported as skipped: tests/root (requires root*"])


def test_custom_test_dir_name(pytester: pytest.Pytester) -> None:
    pytester.makeini("[pytest]\nupk_test_dirs = checks\n")
    write(pytester, "checks/arch/arm64_darwin/test_mac.py", BOOM)
    pytester.runpytest("--simulate-platform", "x86_64_linux").assert_outcomes(skipped=1)


def test_marker_without_arguments_is_a_usage_error(pytester: pytest.Pytester) -> None:
    write(
        pytester,
        "test_bad.py",
        """
        import pytest

        @pytest.mark.platform()
        def test_x():
            pass
        """,
    )
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*@pytest.mark.platform needs at least one argument*"])


def test_bad_simulated_platform_is_a_usage_error(pytester: pytest.Pytester) -> None:
    result = pytester.runpytest("--simulate-platform", "darwin")
    assert result.ret == pytest.ExitCode.USAGE_ERROR


def test_explicit_p_option_does_not_double_register(pytester: pytest.Pytester) -> None:
    write(pytester, "test_ok.py", "def test_ok(command_recorder):\n    pass\n")
    pytester.runpytest("-p", "uni_plat_kit_testing").assert_outcomes(passed=1)


def test_simulation_ends_with_the_session(pytester: pytest.Pytester) -> None:
    from uni_plat_kit_core import platforms

    before = platforms.current_key()
    write(pytester, "test_ok.py", "def test_ok():\n    pass\n")
    pytester.runpytest("--simulate-platform", "riscv64_plan9").assert_outcomes(passed=1)
    assert platforms.current_key() == before
