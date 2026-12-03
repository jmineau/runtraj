"""The ``runtraj-commands`` directive: each ``runtraj`` command, its help and its options, from the CLI itself."""

from __future__ import annotations

import re

import typer
from docutils import nodes
from docutils.statemachine import StringList
from sphinx.util.docutils import SphinxDirective
from sphinx.util.nodes import nested_parse_with_titles


def _plain(text: str) -> str:
    """Return help text as one RST paragraph: RST's markup escaped, ``--options`` as code (not en dashes)."""
    text = re.sub(r"([\\`*_|\[\]])", r"\\\1", " ".join(text.split()))
    return re.sub(r"(?<![\w-])(--[a-z][\w-]*)", r"``\1``", text)


class RuntrajCommands(SphinxDirective):
    """A section for each command of ``runtraj``: its help, then its argument and options."""

    def run(self):
        """Return the sections, parsed from RST built from the commands' help."""
        from runtraj.cli import app

        lines: list[str] = []
        for name, command in typer.main.get_command(app).commands.items():
            title = f"runtraj {name}"
            lines += [title, "~" * len(title), ""]
            lines += [
                line
                for part in (command.help or "").split("\n\n")
                for line in (_plain(part), "")
            ]
            for param in command.params:
                if param.hidden:
                    continue
                names = ", ".join(f"``{opt}``" for opt in param.opts)
                if not param.opts[0].startswith("-"):
                    names = f"``{param.name.upper()}``"
                text = _plain(param.help or "")
                if param.default is not None and not getattr(param, "is_flag", False):
                    text += f" Default: ``{param.default}``."
                lines += [names, f"   {text}", ""]
        section = nodes.section()
        section.document = self.state.document
        nested_parse_with_titles(
            self.state, StringList(lines, source="runtraj.cli"), section
        )
        return section.children


def setup(app):
    """Register the directive."""
    app.add_directive("runtraj-commands", RuntrajCommands)
    return {"parallel_read_safe": True}
