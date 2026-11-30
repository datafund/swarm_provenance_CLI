"""The README quick start and the examples pass --free or --x402 where the gateway asks for payment.

Without one of these global options, an upload against the default gateway
is refused with HTTP 402 (payment required). The test collects every
`swarm-prov-upload` invocation from the README quick start and from the files
under examples/ (READMEs, shell scripts, Python scripts and CI templates)
and checks that each paid command (`upload`, `upload-collection`,
`stamps extend`) that runs against the default gateway carries `--free` or
`--x402` (or FREE_TIER=true / X402_ENABLED=true). It also checks that every
invocation parses with the CLI's own option definitions, so the option sits
where the parser accepts it (a global option goes before the command).
"""

import ast
import re
import shlex
from pathlib import Path

import click
import pytest
import typer

from swarm_provenance_uploader.cli import app

ROOT = Path(__file__).parent.parent
EXAMPLES_DIR = ROOT / "examples"
PROG = "swarm-prov-upload"

CLI = typer.main.get_command(app)
COMMANDS = set(CLI.commands)
# Global options of the main callback that take a value
GLOBAL_VALUE_OPTIONS = {
    opt for p in CLI.params if isinstance(p, click.Option) and not p.is_flag
    for opt in p.opts
}
PAYMENT_OPTIONS = {"--free", "--x402"}
PAYMENT_ENV = {"FREE_TIER=true", "X402_ENABLED=true"}


def _readme_quick_start():
    text = (ROOT / "README.md").read_text()
    start = text.index("## Quick start")
    end = text.index("\n## ", start + 1)
    return text[start:end]


def _code_blocks(markdown):
    return "\n".join(re.findall(r"```[^\n]*\n(.*?)```", markdown, re.S))


def _shell_invocations(text):
    """(env prefix, tokens after the program name) for each shell command line."""
    text = re.sub(r"\\\n", " ", text)  # backslash continuations
    found = []
    for line in text.splitlines():
        for m in re.finditer(re.escape(PROG) + r"(?=\s)", line):
            before, rest = line[:m.start()], line[m.end():]
            # The command ends at a redirection, pipe, list operator or closing $( )
            rest = re.split(r"\s2>|\s&>|\)|\|\||&&|\||;", rest)[0]
            if before.count('"') % 2:  # inside a double-quoted string (echo)
                rest = rest.split('"')[0]
            try:
                tokens = shlex.split(rest, comments=True)
            except ValueError:
                continue
            env = set(re.findall(r"(\w+=\S+)\s", before))
            # An unquoted $VAR can expand to several words: not parsed
            complete = not re.search(r'(?<!")\$\w', rest)
            found.append((env, tokens, complete))
    return found


def _yaml_invocations(text):
    """Like _shell_invocations; a folded YAML scalar continues on indented lines."""
    lines, out = text.splitlines(), []
    for i, line in enumerate(lines):
        if PROG not in line:
            continue
        indent = len(line) - len(line.lstrip())
        cmd = line
        for nxt in lines[i + 1:]:
            if nxt.strip() and len(nxt) - len(nxt.lstrip()) > indent and not nxt.strip().startswith("- "):
                cmd = cmd.rstrip("\\ ") + " " + nxt.strip()
            else:
                break
        out.append(cmd)
    return _shell_invocations("\n".join(out))


def _python_invocations(text):
    """Leading string arguments of run_cli(...) calls and of list literals."""
    found = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "run_cli":
            items = node.args
        elif isinstance(node, ast.List):
            items = node.elts
        else:
            continue
        tokens = []
        for item in items:
            if not (isinstance(item, ast.Constant) and isinstance(item.value, str)):
                break
            tokens.append(item.value)
        complete = len(tokens) == len(items)  # else the rest is built at run time
        if tokens and tokens[0] == PROG:
            tokens = tokens[1:]
        found.append((set(), tokens, complete))
    return found


def _invocations():
    sources = [("README.md (Quick start)", _shell_invocations(_code_blocks(_readme_quick_start())))]
    for path in sorted(EXAMPLES_DIR.rglob("*")):
        rel = str(path.relative_to(ROOT))
        if path.suffix == ".md":
            sources.append((rel, _shell_invocations(_code_blocks(path.read_text()))))
        elif path.suffix == ".sh":
            sources.append((rel, _shell_invocations(path.read_text())))
        elif path.suffix in (".yml", ".yaml"):
            sources.append((rel, _yaml_invocations(path.read_text())))
        elif path.suffix == ".py":
            sources.append((rel, _python_invocations(path.read_text())))
    result = []
    for name, found in sources:
        for env, tokens, complete in found:
            split = _split_globals(tokens)
            if split is not None:
                result.append((name, env, tokens, *split, complete))
    return result


def _split_globals(tokens):
    """(global options, command words) or None when the tokens are not an invocation."""
    i = 0
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in GLOBAL_VALUE_OPTIONS else 1
    if i >= len(tokens) or tokens[i] not in COMMANDS:
        return None
    return tokens[:i], tokens[i:]


def _is_paid_on_default_gateway(env, globals_, words):
    paid = words[0] in ("upload", "upload-collection") or words[:2] == ["stamps", "extend"]
    local = any(g in ("local",) for g in globals_) and ("--backend" in globals_ or "-b" in globals_)
    custom_gateway = "--gateway-url" in globals_ or any(e.startswith("PROVENANCE_GATEWAY_URL=") for e in env)
    return paid and not local and not custom_gateway


INVOCATIONS = _invocations()


def test_invocations_are_found():
    """The extraction finds the documented uploads (guards the test itself)."""
    names = {name for name, *_ in INVOCATIONS}
    assert "README.md (Quick start)" in names
    assert "examples/08-ci-cd-integration/github-action.yml" in names
    assert "examples/08-ci-cd-integration/gitlab-ci.yml" in names
    assert "examples/04-batch-processing/batch_upload.py" in names
    uploads = [i for i in INVOCATIONS if i[4][0] == "upload"]
    assert len(uploads) > 40


def test_paid_invocations_pass_free_or_x402():
    missing = [
        f"{name}: {PROG} {shlex.join(tokens)}"
        for name, env, tokens, globals_, words, _ in INVOCATIONS
        if _is_paid_on_default_gateway(env, globals_, words)
        and not (PAYMENT_OPTIONS & set(globals_) or PAYMENT_ENV & env)
    ]
    assert not missing, "Paid command without --free or --x402:\n" + "\n".join(missing)


def _parse(args):
    """Parse args with the CLI's definitions without running any command."""
    ctx = CLI.make_context(PROG, args)
    cmd, rest = CLI, ctx.protected_args + ctx.args
    while isinstance(cmd, click.Group):
        _, cmd, rest = cmd.resolve_command(ctx, rest)
        ctx = cmd.make_context(cmd.name, rest, parent=ctx)
        rest = ctx.protected_args + ctx.args if isinstance(cmd, click.Group) else []


@pytest.mark.parametrize(
    "name,tokens",
    [(i[0], i[2]) for i in INVOCATIONS if i[5] and "--version" not in i[2]],
    ids=lambda v: v if isinstance(v, str) else " ".join(v)[:60],
)
def test_documented_invocation_parses(name, tokens, tmp_path):
    data_file = tmp_path / "data.txt"
    data_file.write_text("x")
    args = []
    for token in tokens:
        # Placeholders and shell variables get a value the option accepts
        option = args[-1] if args else None
        if option == "--file":
            token = str(data_file)  # the file must exist
        elif option in ("--output-dir", "-o"):
            token = str(tmp_path)
        elif re.search(r"[<$]|\.\.\.", token):
            token = "a" * 64
        args.append(token)
    try:
        _parse(args)
    except click.UsageError as e:
        pytest.fail(f"{name}: {PROG} {shlex.join(tokens)}: {e.format_message()}")
