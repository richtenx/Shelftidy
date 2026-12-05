"""The README's "Commands" section must describe every command and option."""

from pathlib import Path

import pytest
import typer

from shelftidy.cli import app

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
SECTION = README.split("\n## Commands\n")[1].split("\n## ")[0]
TOP = typer.main.get_command(app).commands
# Every command, with a group's commands named like "dumps download".
COMMANDS = {
    **TOP,
    **{
        f"{name} {sub}": command
        for name, group in TOP.items()
        for sub, command in getattr(group, "commands", {}).items()
    },
}


def test_groups_commands_are_included():
    assert "dumps download" in COMMANDS


@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_every_command_is_listed(name):
    assert f"`shelftidy {name}" in SECTION


@pytest.mark.parametrize("name", sorted(n for n in COMMANDS if n != "organize"))
def test_every_command_has_examples(name):
    heading = name.split()[0]  # a group's commands are under the group's heading
    examples = SECTION.split(f"\n### {heading}\n")[1].split("\n### ")[0]
    assert f"\nshelftidy {name}" in examples


@pytest.mark.parametrize(
    "option",
    sorted(
        {
            flag
            for command in COMMANDS.values()
            for param in command.params
            if param.param_type_name == "option"
            for flag in [*param.opts, *param.secondary_opts]
            if flag != "--help"
        }
    ),
)
def test_every_option_is_listed(option):
    assert f"`{option}" in SECTION


def test_install_command_is_one_that_works():
    # `uv tool install git+https://...` fails: the repository uses SHA-256 git objects
    assert "uv tool install https://github.com/richtenx/Shelftidy/archive/" in README
    assert "git+https://" not in README
