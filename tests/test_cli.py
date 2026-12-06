"""Direct tests for the argument parser (cli.build_parser).

The command tests reach the parser only through `main` with the flags each one needs;
these pin the defaults, choices and required arguments that README.md and
ARCHITECTURE.md § CLI document, without running a command.
"""

import pytest

from roam_usd import __version__, cli
from roam_usd.generate import MAX_CAVE_DEPTH


def parse(*argv: str):
    return cli.build_parser().parse_args(list(argv))


def parse_error(capsys, *argv: str) -> str:
    with pytest.raises(SystemExit) as exc:
        parse(*argv)
    assert exc.value.code == 2
    return capsys.readouterr().err


def test_export_defaults():
    args = parse("export", "saves/defaultsavefile")
    assert args.func is cli._cmd_export
    assert args.save == "saves/defaultsavefile"
    assert args.world is None and args.output is None and args.roam is None
    assert args.binary is False
    assert args.levels == "all"


def test_export_flags():
    args = parse(
        "export", "b.json", "--world", "w", "-o", "x.usdc", "--binary", "--levels", "surface"
    )
    assert (args.world, args.output, args.binary, args.levels) == ("w", "x.usdc", True, "surface")
    assert parse("export", "s", "--roam", "roam-clone").roam == "roam-clone"


def test_export_rejects_unknown_levels(capsys):
    assert "invalid choice" in parse_error(capsys, "export", "s", "--levels", "caves")


def test_generate_defaults():
    args = parse("generate", "--roam", "roam-clone", "--seed", "3")
    assert args.func is cli._cmd_generate
    assert args.roam == "roam-clone"
    assert args.seed == 3 and args.seeds is None
    assert args.radius == 2
    assert args.cave_depth == MAX_CAVE_DEPTH == 3
    assert args.output == "out"
    assert args.no_home is False and args.binary is False and args.keep_saves is False
    assert args.roam_python is None


def test_generate_flags():
    args = parse(
        "generate",
        "--roam",
        "r",
        "--seeds",
        "1..4",
        "--radius",
        "1",
        "--cave-depth",
        "0",
        "--no-home",
        "--binary",
        "-o",
        "batch",
        "--roam-python",
        "py",
        "--keep-saves",
    )
    assert args.seed is None and args.seeds == "1..4"
    assert (args.radius, args.cave_depth, args.output, args.roam_python) == (1, 0, "batch", "py")
    assert args.no_home is True and args.binary is True and args.keep_saves is True


def test_generate_cave_depth_is_limited_to_roams_depth(capsys):
    assert parse("generate", "--roam", "r", "--seed", "1", "--cave-depth", "3").cave_depth == 3
    err = parse_error(capsys, "generate", "--roam", "r", "--seed", "1", "--cave-depth", "4")
    assert "--cave-depth" in err and "invalid choice" in err


def test_generate_needs_a_seed_choice(capsys):
    err = parse_error(capsys, "generate", "--roam", "r")
    assert "one of the arguments --seed --seeds is required" in err


def test_generate_needs_roam(capsys):
    assert "--roam" in parse_error(capsys, "generate", "--seed", "1")


def test_generate_seed_must_be_an_integer(capsys):
    assert "invalid int value" in parse_error(capsys, "generate", "--roam", "r", "--seed", "x")


def test_info_parses_save_and_world():
    args = parse("info", "roam-saves-2026.json", "--world", "w")
    assert args.func is cli._cmd_info
    assert (args.save, args.world) == ("roam-saves-2026.json", "w")
    assert parse("info", "s").world is None


def test_version_prints_package_version(capsys):
    with pytest.raises(SystemExit) as exc:
        parse("--version")
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"roam-usd {__version__}"
