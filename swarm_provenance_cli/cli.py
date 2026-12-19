import click
import contextlib
import functools
import typer
from typer.core import TyperGroup
from typing import List, NoReturn, Optional
from typing_extensions import Annotated
from pathlib import Path
import sys
import time
import json
import re
import shlex
import uuid
import warnings

from . import config, __version__
from ._requirements import INSTALL_ETH_ACCOUNT, INSTALL_SIGNING_DEPS
from .core import file_utils, swarm_client, metadata_builder
from .core.gateway_client import GatewayClient, is_insecure_gateway_url, is_valid_idempotency_key
from .core.gateway_client import USE_FREE_TIER, free_tier_alternatives, paying_instead_warning
from .core.gateway_client import _offers_mainnet
from .core.gateway_client import _sanitize_gateway_text, gateway_error_text
from .core.x402_client import gateway_default_network, normalize_network
from .models import ProvenanceMetadata, RawProvenanceMetadata, ValidationError
from . import exceptions
from .chain.redact import PLACEHOLDER as REDACTED, redact_url, redact_urls
from .chain.redact import redact_gateway_text, redact_gateway_url

# --json (#211, #241): the stream that gets the command's JSON document (None
# when JSON output is off), and whether the document has been written.
_json_output = {"stream": None, "written": False}


def _gw_url(url: Optional[str]) -> Optional[str]:
    """A gateway (or backend) URL as it may be printed (#275).

    Unchanged when it has no credentials, path, query or fragment; otherwise
    only its scheme, host and port.
    """
    return redact_gateway_url(url)


def _gw_clean(text, limit: int = 80) -> Optional[str]:
    """Free text from the gateway or the network (a message, an error, a code),
    first without the gateway URL's secret parts (#275), then cleaned of
    control characters and cut to ``limit``.

    Only for free text: structured values (addresses, hashes, signatures,
    timestamps, amounts, IDs, values from local files) are cleaned with
    _sanitize_gateway_text alone and never redacted, so they print exactly.

    Redacting before the cut matters: a path cut to length no longer matches
    the path it has to hide. For a gateway URL with nothing to hide this is
    _sanitize_gateway_text unchanged.
    """
    if text is None or text == "":
        return None
    return _sanitize_gateway_text(_gw_err(text), limit=limit)


def _gw_err(e) -> str:
    """The text of an error from a gateway request, without the secret parts
    of the configured gateway URL (#275). Unchanged for a gateway URL with
    nothing to hide. ``e`` may be an exception or a string."""
    return redact_gateway_text(_gw_str(e), _backend_config["gateway_url"]) or ""


def _gw_str(e) -> str:
    """str(e), except that a pydantic ValidationError leaves out the values it
    repeats when the gateway URL has something to hide (gateway_error_text)."""
    return gateway_error_text(e, _backend_config["gateway_url"])


@contextlib.contextmanager
def _json_mode(enabled: bool, redirect: bool = True):
    """Run a command with JSON output on or off.

    With JSON output on, stdout carries one JSON document: everything else
    that is printed to stdout (progress, prompts, library debug lines) goes
    to stderr while the command runs, and _echo_json writes the document to
    the real stdout. sys.stdout is restored on exit, also when the command
    raises. The redirect is process-wide: it replaces sys.stdout for every
    thread while the command runs. With JSON output off, _json_error does
    nothing.
    """
    previous = dict(_json_output)
    _json_output.update(stream=sys.stdout if enabled else None, written=False)
    try:
        if enabled and redirect:
            with contextlib.redirect_stdout(sys.stderr):
                try:
                    yield
                finally:
                    sys.stdout.flush()  # print() output that is still buffered
        else:
            yield
    finally:
        written = _json_output["written"]
        _json_output.update(previous)
        # An outer _json_mode (the command group's) must not print a second document
        _json_output["written"] = previous["stream"] is not None and (previous["written"] or written)


def _echo_json(text: str) -> None:
    """Print the command's JSON document on stdout, also while stdout goes to stderr."""
    typer.echo(text, file=_json_output["stream"])
    _json_output["written"] = True


def _json_error(error: str, message: str, **extra) -> None:
    """With --json, print an error document on stdout: {"error": ..., "message": ..., **extra}.

    Without --json, or when the command already printed its JSON document,
    it does nothing, so stdout never carries two documents. The caller still
    prints its text error (with --json it goes to stderr) and exits with its
    own exit code.
    """
    if _json_output["stream"] is None or _json_output["written"]:
        return
    if _unused_stamp["id"] and "unused_stamp_id" not in extra:
        # A stamp this command bought or took from the pool: reuse it with --stamp-id
        extra["unused_stamp_id"] = _unused_stamp["id"]
    _echo_json(json.dumps({"error": error, "message": message, **extra}, indent=2))


def _upload_collection_command(func):
    """The upload-collection wrapper: runs it in _json_mode when --json (output_json) is set.

    An error the command does not handle exits 1 with an upload_failed
    document (with --json) and a redacted text error; with -v, the redacted
    traceback is printed to stderr first, as for the chain commands.
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with _json_mode(bool(kwargs.get("output_json"))):
            try:
                return func(*args, **kwargs)
            except (click.exceptions.Exit, click.exceptions.Abort, click.ClickException):
                raise
            except Exception as e:
                _print_chain_traceback(e, bool(kwargs.get("verbose")))
                detail = _gw_err(redact_urls(_gw_str(e)))
                message = f"Upload failed: {type(e).__name__}" + (f": {detail}" if detail else "")
                _json_error("upload_failed", message)
                typer.secho(f"ERROR: {message}", fg=typer.colors.RED, err=True)
                raise typer.Exit(code=1)
    return wrapper


class _JsonErrorsGroup(TyperGroup):
    """The top-level command group: with --json, errors before the command runs are JSON too.

    The global option checks in main() and usage errors (exit 2) happen
    before the command reads its own --json option. Group JSON mode is on
    only when the command line names a command that has a --json option,
    and that option is set (not an option value, not after "--").
    """

    @staticmethod
    def _drop_flag_values(command, args, help_names=("--help",)):
        """--flag=value becomes --flag for a boolean flag of command (help included).

        A value for a flag is a usage error, and click's resilient parsing
        stops at it, before the tokens that follow (such as --json). The
        tokens are walked as the parser reads them:
        - a long option that takes a value and has no "=" skips its value
          (which can be "--" or a command name);
        - a short-option cluster such as -vt is read letter by letter: at the
          first letter whose option takes a value, the value is the rest of
          the token if letters follow, otherwise the next token(s);
        - a "--" that is not a value ends the options;
        - a bare "-" is a positional, as for click;
        - for a group, the first token that is neither an option nor a value
          is its subcommand.

        Returns the rewritten tokens and the index of the "--" that ended the
        options, or None.
        """
        options = [p for p in command.params if isinstance(p, click.Option)]
        flags = {name for p in options if p.is_flag
                 for name in (*p.opts, *p.secondary_opts) if name.startswith("--")}
        flags.update(name for name in help_names if name.startswith("--"))
        takes_value = {name: p.nargs for p in options if not p.is_flag and not p.count
                       for name in p.opts}
        is_group = isinstance(command, click.Group)
        out = list(args)
        i = 0
        while i < len(out):
            token = out[i]
            if token == "--":
                return out, i
            if token.startswith("--"):
                name, has_value, _ = token.partition("=")
                if has_value and name in flags:
                    out[i] = name
                elif not has_value and token in takes_value:
                    i += takes_value[token]  # skip the option's value
            elif token.startswith("-") and token != "-":
                for position, letter in enumerate(token[1:], start=2):
                    if "-" + letter in takes_value:
                        if position == len(token):
                            i += takes_value["-" + letter]  # the value is the next token
                        break  # otherwise the rest of the token is the value
            elif is_group:
                break  # the subcommand: the rest are its tokens
            i += 1
        return out, None

    def _json_requested(self, args) -> bool:
        """True if the command that args name has a --json option, and args set it.

        --json=<value> counts as set: the usage error is then a JSON document.
        """
        try:
            help_names = self.context_settings.get("help_option_names") or ["--help"]
            tokens, end = self._drop_flag_values(self, args, help_names)
            # click's parser consumes the list it is given: pass copies
            ctx = self.make_context(self.name or "swarm-prov-upload", list(tokens),
                                    resilient_parsing=True, ignore_unknown_options=True)
            command, rest = self, [*ctx.protected_args, *ctx.args]
            while isinstance(command, click.Group):
                if end is not None:
                    rest = tokens[end + 1:]  # after "--", the next token is the command name
                else:
                    while rest and rest[0].startswith("-") and rest[0] != "-":
                        rest.pop(0)  # an unknown option before the subcommand ("-" is a name)
                if not rest:
                    return False
                name, command, rest = command.resolve_command(ctx, rest)
                if command is None:
                    return False
                tokens, end = self._drop_flag_values(command, rest, ctx.help_option_names)
                ctx = command.make_context(name, list(tokens), parent=ctx,
                                           resilient_parsing=True, ignore_unknown_options=True)
                rest = [*ctx.protected_args, *ctx.args]
            return any(p.name == "output_json" for p in command.params) and bool(ctx.params.get("output_json"))
        except Exception:
            return False

    def main(self, args=None, *main_args, **kwargs):
        requested = self._json_requested(sys.argv[1:] if args is None else args)
        with _json_mode(requested, redirect=False):
            return super().main(args, *main_args, **kwargs)

    def parse_args(self, ctx, args):
        try:
            return super().parse_args(ctx, args)
        except click.UsageError as e:
            _json_error("invalid_input", e.format_message())
            raise

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except click.UsageError as e:
            _json_error("invalid_input", e.format_message())
            raise
        except click.ClickException as e:  # for example click.FileError; keeps its exit code
            _json_error("invalid_input", e.format_message())
            raise
        except KeyboardInterrupt:
            _json_error("interrupted", "Interrupted.")
            raise
        except click.exceptions.Abort:
            _json_error("aborted", "Aborted.")
            raise


# No local variables in a traceback: they hold the gateway URL and keys (#275)
app = typer.Typer(help="CLI for data provenance on Swarm: upload, notary-sign, verify and anchor records on-chain.",
                  cls=_JsonErrorsGroup, pretty_exceptions_show_locals=False)
stamps_app = typer.Typer(help="Manage postage stamps.")
app.add_typer(stamps_app, name="stamps")
x402_app = typer.Typer(help="x402 payment configuration and status.")
app.add_typer(x402_app, name="x402")
notary_app = typer.Typer(help="Notary signing service commands.")
app.add_typer(notary_app, name="notary")
chain_app = typer.Typer(help="On-chain provenance anchoring (optional).")
app.add_typer(chain_app, name="chain")


def _version_callback(ctx: typer.Context, value: bool):
    """Print version and exit."""
    if value and not ctx.resilient_parsing:
        typer.echo(f"swarm-prov-upload {__version__}")
        raise typer.Exit()


def _show_local_backend_warning():
    """Show deprecation warning for local backend usage."""
    if not _backend_config.get("_warning_shown"):
        typer.secho(
            "\n⚠️  Note: Local Bee backend is intended for development/testing.",
            fg=typer.colors.YELLOW,
            err=True
        )
        typer.secho(
            "   For production use, consider the gateway: --backend gateway\n",
            fg=typer.colors.YELLOW,
            err=True
        )
        _backend_config["_warning_shown"] = True

# Global state for backend configuration
_backend_config = {
    "backend": config.BACKEND,
    "gateway_url": config.GATEWAY_URL,
    "bee_url": config.BEE_GATEWAY_URL,
    "free_tier": config.FREE_TIER,
}

# Global state for x402 payment configuration
_x402_config = {
    "enabled": config.X402_ENABLED,
    "auto_pay": config.X402_AUTO_PAY,
    "max_auto_pay_usd": config.X402_MAX_AUTO_PAY_USD,
    # Whether the limit was set (X402_MAX_AUTO_PAY_USD or --max-pay), not the built-in 1.00 (#257)
    "max_auto_pay_set": config.X402_MAX_AUTO_PAY_USD_SET,
    # None: the network follows the gateway (#257); see _x402_network()
    "network": normalize_network(config.X402_NETWORK),
    "network_source": "X402_NETWORK" if config.X402_NETWORK else None,
    "expected_pay_to": config.X402_EXPECTED_PAY_TO,
    # auto | v1 | v2 (#249); kept as written, checked where a client is built
    "protocol": config.X402_PROTOCOL,
}

# Payments sent during this command (reset per invocation in main())
_x402_session = {"spent": 0, "payments": 0, "reported": False,
                 # One Idempotency-Key per command (#124): sent with every paid
                 # request, so a retry is answered from the first result.
                 "idempotency_key": None, "idempotency_key_given": False}

# A stamp this command bought or took from the pool and has not used yet.
# If the command fails before the upload completes, its ID is repeated with a
# --stamp-id hint so a retry does not buy another one (reset in main()).
_unused_stamp = {"id": None, "how": None}

# Global state for chain / blockchain configuration
_chain_config = {
    "chain": config.CHAIN_NAME,
    "rpc_url": config.CHAIN_RPC_URL,
    "rpc_fallbacks": config.CHAIN_RPC_URLS,
    "contract": config.CHAIN_CONTRACT,
    "wallet_key_env": config.CHAIN_WALLET_KEY_ENV,
    "explorer_url": config.CHAIN_EXPLORER_URL,
    "gas_limit": config.CHAIN_GAS_LIMIT,
    "deploy_block": config.CHAIN_DEPLOY_BLOCK,
    "gas_limit_error": config.CHAIN_GAS_LIMIT_ERROR,
}

# Which chain settings this command got from a global option (reset in
# main()). The printed chain wait command names where each setting came from (#290).
_chain_options_given = {"chain": False, "rpc_url": False}

# The values the global --chain option accepts
CHAIN_OPTION_VALUES = ("base-sepolia", "base")


def _check_gas_limit_setting() -> None:
    """Exit 1 if this chain write would use a bad CHAIN_GAS_LIMIT (#226).

    Only a command with --gas uses the setting, and --gas replaces it.
    """
    error = _chain_config.get("gas_limit_error")
    ctx = click.get_current_context(silent=True)
    if not error or ctx is None or "gas" not in ctx.params or ctx.params["gas"] is not None:
        return
    if ctx.params.get("output_json"):
        # Under _json_mode typer.echo goes to stderr; _json_error writes the one document to stdout
        _json_error("invalid_gas_limit", error)
    else:
        typer.secho(f"ERROR: {error}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


def _get_chain_client(verbose: bool = False, require_wallet: bool = False):
    """
    Create a ChainClient with current chain configuration.

    Args:
        verbose: Enable verbose output.
        require_wallet: Load the wallet key now and exit with the
            configuration hint if it is missing. Commands that write, and
            chain balance, pass True. Read-only commands leave it False, so
            they work without a key (#140).

    Returns:
        Configured ChainClient instance.

    Raises:
        typer.Exit: If dependencies are missing or config is invalid.
    """
    if require_wallet:
        _check_gas_limit_setting()
    try:
        from .core.chain_client import ChainClient
    except ImportError:
        _json_error("missing_dependencies", "Blockchain dependencies not installed.",
                    install=INSTALL_SIGNING_DEPS)
        typer.secho(
            "ERROR: Blockchain dependencies not installed.",
            fg=typer.colors.RED, err=True,
        )
        typer.echo(f"Install with: {INSTALL_SIGNING_DEPS}", err=True)
        raise typer.Exit(code=1)

    try:
        return ChainClient(
            chain=_chain_config["chain"],
            rpc_url=_chain_config["rpc_url"],
            rpc_fallbacks=_chain_config.get("rpc_fallbacks"),
            contract_address=_chain_config["contract"],
            private_key_env=_chain_config["wallet_key_env"],
            explorer_url=_chain_config["explorer_url"],
            gas_limit=_chain_config.get("gas_limit"),
            deploy_block=_chain_config.get("deploy_block"),
            require_wallet=require_wallet,
        )
    except (exceptions.ChainConfigurationError, ValueError) as e:
        # ValueError: an invalid CHAIN_CONTRACT address (#241)
        if isinstance(e.__cause__, ImportError):  # web3 or eth-account is not installed
            _json_error("missing_dependencies", redact_urls(str(e)), install=INSTALL_SIGNING_DEPS)
        else:
            _json_error("configuration_error", f"Chain configuration invalid: {redact_urls(str(e))}")
        typer.secho(f"ERROR: Chain configuration invalid: {redact_urls(str(e))}", fg=typer.colors.RED, err=True)
        if not isinstance(e, (exceptions.ChainIdMismatchError, exceptions.DeployBlockError)):
            # The mismatch message carries its own advice (CHAIN_NAME=localhost),
            # and a DeployBlockError message names CHAIN_DEPLOY_BLOCK.
            # Only commands that sign need the key, so only they name it (#219)
            settings = "CHAIN_NAME, CHAIN_CONTRACT, CHAIN_RPC_URL"
            if require_wallet:
                from .chain.wallet import printable_chain_key_env_name
                typer.echo(
                    f"Check {printable_chain_key_env_name(_chain_config['wallet_key_env'])} environment variable and "
                    f"chain settings ({settings}).",
                    err=True,
                )
            else:
                typer.echo(f"Check chain settings ({settings}).", err=True)
        raise typer.Exit(code=1)


def _format_usdc(raw: int) -> str:
    """Format USDC smallest units with all 6 decimals, e.g. "$0.004000"."""
    return f"${raw // 1_000_000}.{raw % 1_000_000:06d}"


def _x402_network(gateway_url: Optional[str] = None):
    """The x402 network in use and where it came from (#257).

    Returns (network, source): source is the setting that chose it
    ("X402_NETWORK" or "--x402-network"), or None when the network follows
    the gateway (gateway_url, else the configured gateway URL).
    """
    if _x402_config["network"]:
        return _x402_config["network"], _x402_config.get("network_source") or "X402_NETWORK"
    return gateway_default_network(gateway_url or _backend_config["gateway_url"]), None


def _auto_pay_cap_set() -> bool:
    """Whether auto-pay may pay on Base mainnet: a limit above 0 was set (#257)."""
    limit = _auto_pay_limit()
    return bool(_x402_config.get("max_auto_pay_set") and limit is not None and limit > 0)


def _x402_payment_callback(amount_usd: str, description: str, option=None) -> bool:
    """
    Callback for x402 payment confirmation prompts.

    Shows what will be signed, read from the selected payment option (network,
    recipient, token), and defaults to No: a bare Enter or a piped newline
    does not pay.

    Args:
        amount_usd: Formatted amount string (e.g., "$0.050000")
        description: Description of what the payment is for
        option: The selected X402PaymentOption, if the client passes it

    Returns:
        True if user confirms, False otherwise
    """
    from .core.x402_client import USDC_CONTRACTS

    network = option.network if option is not None else _x402_network()[0]
    typer.echo("")
    typer.secho(f"Payment required: {amount_usd} USDC", fg=typer.colors.YELLOW, bold=True)
    if normalize_network(network) == "base":
        typer.secho("  Real money: this pays real USDC on Base mainnet.", fg=typer.colors.RED, bold=True)
    typer.echo(f"  For:     {description}")
    typer.echo(f"  Network: {network}")
    if option is not None:
        typer.echo(f"  Pay to:  {option.payTo}")
        # Looked up by the v1 name: the option may name a CAIP-2 id (#205)
        typer.echo(f"  Asset:   USDC {option.asset or USDC_CONTRACTS.get(normalize_network(network), '?')}")
    if _x402_session["payments"]:
        typer.echo(
            f"  Already sent in this command: {_format_usdc(_x402_session['spent'])} USDC "
            f"({_x402_session['payments']} payment(s))"
        )

    # Prompt for confirmation
    try:
        confirm = typer.confirm("Pay now?", default=False)
    except click.exceptions.Abort:
        # No input (stdin closed, e.g. a script or an agent): never pay.
        typer.echo("\nNo answer (no input): payment not confirmed.", err=True)
        return False
    if confirm:
        typer.echo("Processing payment...")
    return confirm


def _record_x402_payment(payment: dict):
    """x402_on_payment_sent hook: add a sent payment to this command's total."""
    try:
        _x402_session["spent"] += int(payment.get("amount") or 0)
    except (TypeError, ValueError):
        pass
    _x402_session["payments"] += 1


def _gateway_stamp_info(gw_client, stamp_id: str, verbose: bool) -> Optional[dict]:
    """The gateway's stamp details as the dict the usability check reads."""
    stamp_details = gw_client.get_stamp(stamp_id, verbose=verbose)
    if not stamp_details:
        return None
    return {
        "usable": stamp_details.usable,
        "batchTTL": stamp_details.batchTTL,
    }


def _wait_for_stamp_usable(stamp_id: str, get_stamp_info, stamp_source: str,
                           stamp_check_retries: int, stamp_check_interval: int, verbose: bool):
    """Poll until the stamp is usable; exit 1 if it is not usable after all retries.

    stamp_source is "existing", "pool" or "bought" and picks the first message.
    get_stamp_info() returns a dict with "usable" and "batchTTL", or None.
    """
    if stamp_source == "existing":
        typer.echo(f"Verifying stamp is usable...")
    elif stamp_source == "pool":
        typer.echo(f"Verifying pooled stamp is usable...")
    else:
        typer.echo(f"Waiting for stamp to become usable (up to {stamp_check_retries * stamp_check_interval // 60} minutes)...")
    stamp_is_ready_for_upload = False
    for i in range(stamp_check_retries):
        if not verbose:
            # Simple progress indicator for non-verbose mode
            typer.echo(f"Checking stamp usability (attempt {i+1}/{stamp_check_retries})... ", nl=False)

        try:
            stamp_info = get_stamp_info()

            if stamp_info:
                usable = stamp_info.get("usable", False)
                batch_ttl_seconds = stamp_info.get("batchTTL")  # TTL in seconds

                if verbose:
                    ttl_str = f"{batch_ttl_seconds // 60}m {batch_ttl_seconds % 60}s" if batch_ttl_seconds is not None else "N/A"
                    typer.echo(f"    Attempt {i+1}: Stamp found - Usable={_sanitize_gateway_text(str(usable)) or ''}, "
                               f"TTL={ttl_str}")

                # Only the usable flag decides; the gateway may send it as null
                if usable:
                    stamp_is_ready_for_upload = True
                    if not verbose: typer.echo(typer.style("OK", fg=typer.colors.GREEN))
                    else: typer.secho(f"    Stamp {stamp_id.lower()} is now USABLE!", fg=typer.colors.GREEN)
                    break
                else:
                    if not verbose: typer.echo("retrying...")
            else:
                if not verbose: typer.echo("not found, retrying...")

        except typer.Exit:
            raise  # already reported, e.g. an invalid auto-pay limit (#152)
        except Exception as e:
            if not verbose: typer.echo(typer.style("error checking, retrying...", fg=typer.colors.YELLOW))
            else: typer.echo(f"    Warning: Error during stamp info check on attempt {i+1}: {_gw_err(e)}")


        if i < stamp_check_retries - 1:
            if verbose:
                typer.echo(f"    Waiting {stamp_check_interval}s before next check...")
            time.sleep(stamp_check_interval)
        elif not stamp_is_ready_for_upload and not verbose:  # Last attempt failed, print newline
            typer.echo(typer.style("failed.", fg=typer.colors.RED))


    if not stamp_is_ready_for_upload:
        _json_error("stamp_not_usable", f"Stamp {stamp_id.lower()} did not become USABLE after "
                    f"{stamp_check_retries} retries.", stamp_id=stamp_id.lower())
        typer.secho(f"ERROR: Stamp {stamp_id.lower()} did not become USABLE after {stamp_check_retries} retries.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


def _hold_unused_stamp(stamp_id: str, how: str):
    """Remember a stamp this command acquired until the upload that uses it succeeds."""
    _unused_stamp.update(id=stamp_id, how=how)


def _echo_unused_stamp_hint():
    """On a failed command, repeat the ID of the stamp it acquired, with a reuse hint."""
    stamp_id = _unused_stamp["id"]
    if not stamp_id:
        return
    typer.secho(f"\nThe stamp {_unused_stamp['how']} for this command can be reused:", fg=typer.colors.YELLOW, err=True)
    typer.echo(f"  {stamp_id}", err=True)
    # Conditional on purpose: after an unknown payment outcome the user must
    # not simply retry; this only says what to add when they do.
    typer.echo(f"If you run the command again, add --stamp-id {stamp_id} "
               "to use this stamp instead of buying another.", err=True)
    _unused_stamp.update(id=None, how=None)


def _echo_x402_spent(err: bool = False):
    """Print the total sent in this command, if anything was paid (once per command)."""
    if _x402_session["payments"] and not _x402_session["reported"]:
        typer.echo(
            f"Payments sent: {_format_usdc(_x402_session['spent'])} USDC "
            f"({_x402_session['payments']} payment(s))",
            err=err,
        )
        _x402_session["reported"] = True


_X402_EXPLORERS = {
    "base-sepolia": "https://sepolia.basescan.org",
    "base": "https://basescan.org",
}


# A hedge, not a measured fact: swarm_connect models about 120 s of stamp
# propagation after a purchase (STAMP_PROPAGATION_SECONDS).
_PURCHASE_TIMING_NOTE = ("It may show Usable: No, or not be listed yet, for a few minutes "
                         "after the purchase.")


def _wallet_stamps_command(e: exceptions.PaymentOutcomeUnknownError) -> Optional[str]:
    """The command that lists the payer's stamps, or None when the payer is not known."""
    return f"swarm-prov-upload stamps list --wallet {e.payer} --full" if e.payer else None


# The payment-taken messages: no refund promise while the software is alpha.
_ALPHA_REFUND_NOTE = ("Refunds should not be expected during the alpha. "
                      "Send feedback to info@datafund.io.")


def _report_payment_outcome(e: exceptions.PaymentOutcomeUnknownError, action: str,
                            final_step: bool = False, final_note: Optional[str] = None,
                            final_stdout: Optional[List[str]] = None,
                            check: Optional[str] = None, missing: str = "result",
                            check_note: Optional[str] = None):
    """
    Explain a paid request whose payment may have been taken, then exit.

    Printed without --verbose: the identifiers are what the user needs to check
    the payment on-chain or ask the operator for the result, and a
    re-run would sign a new authorization and pay again.

    Args:
        e: The payment outcome error raised by the gateway client.
        action: What was being paid for, e.g. "the stamp purchase".
        final_step: The paid request is the command's last step, so its
            success (IDEMPOTENCY_KEY_DELIVERED_NOT_STORED) is the command's.
        final_note: For a final step that is not an upload: what to print
            when it succeeded but its result cannot be returned.
        final_stdout: With final_note: the command's normal success lines,
            printed to stdout in that case, so a script sees them with exit 0.
        check: For a paid 2xx answer that could not be read
            (PaymentResultUnreadableError): a command that shows whether the
            request worked, for example `stamps info <id>` (#216).
        missing: For that case without `check`: what the answer should have
            given, for example "Swarm reference" or "batch ID".
        check_note: For that case with `check`: how to read its output.

    Raises:
        typer.Exit: Always; code 0 when the final step is known to have
            succeeded, 1 otherwise.
    """
    if isinstance(e, exceptions.PaymentDeliveredNotStoredError):
        _report_delivered_not_stored(e, action, final_step, final_note, final_stdout)
    unreadable = isinstance(e, exceptions.PaymentResultUnreadableError)
    if isinstance(e, exceptions.StampPurchasePendingError):
        headline = f"Payment received, but {action} is not confirmed yet."
    elif unreadable:
        # The gateway answers 2xx only after it has done the work (#216)
        headline = f"{action[:1].upper()}{action[1:]} most likely succeeded, but its result could not be read."
    elif e.settled:
        headline = f"Payment was taken, but {action} failed."
    else:
        headline = f"The payment may have been taken: {action} did not complete."
    if unreadable:
        # Most likely worked, so a warning in the style of the others; still exit 1
        typer.secho(f"\nWARNING: {headline}", fg=typer.colors.YELLOW, err=True)
    else:
        typer.secho(f"\nERROR: {headline}", fg=typer.colors.RED, err=True)
    typer.echo(f"  {_gw_err(e)}", err=True)

    valid_until = None
    if e.valid_before:
        from datetime import datetime, timezone
        valid_until = datetime.fromtimestamp(e.valid_before, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    fields = [
        ("Amount", f"{e.amount_usd} USDC" if e.amount_usd else None),
        ("Network", e.network),
        ("Payer", e.payer),
        ("Pay to", e.pay_to),
        ("Nonce", e.nonce),
        ("Valid until", None if e.settled else valid_until),
        ("Transaction", e.transaction),
        ("Idempotency-Key", e.idempotency_key),
    ]
    if isinstance(e, exceptions.StampPurchasePendingError):
        fields += [("Stamp label", e.label), ("Depth", e.depth)]
    elif unreadable and e.label_prefix:
        fields += [("Stamp label", f"{e.label_prefix}<suffix>")]
    for name, value in fields:
        if value is not None:
            typer.echo(f"  {name + ':':<17}{value}", err=True)
    json_fields = {
        name.lower().replace(" ", "_").replace("-", "_"): value for name, value in fields if value is not None}
    if unreadable and check:
        json_fields["check"] = check  # the command that shows whether it worked (#216)
    _json_error("payment_outcome_unknown", f"{headline} {_gw_err(e)}", **json_fields)

    explorer = _X402_EXPLORERS.get(normalize_network(e.network) or "")  # a CAIP-2 id too (#205)
    link = None
    if explorer and e.transaction:
        link = f"{explorer}/tx/{e.transaction}"
    elif explorer and e.payer:
        link = f"{explorer}/address/{e.payer}#tokentxns"
    typer.echo("", err=True)
    if isinstance(e, exceptions.StampPurchasePendingError):
        typer.echo("The stamp is registered to your wallet once the node reports it. "
                   "Do not buy another one.", err=True)
        if e.payer:
            typer.echo("To find it, look for the label above in:", err=True)
            typer.echo(f"  swarm-prov-upload stamps list --wallet {e.payer} --full", err=True)
        if e.idempotency_key:
            typer.echo("Or, once it is confirmed, re-run with the same key: a gateway that "
                       "supports Idempotency-Key answers with the stamp, without charging again:",
                       err=True)
            typer.echo(f"  {_rerun_with_key(e.idempotency_key)}", err=True)
    elif unreadable:
        typer.echo("The gateway answered success, so the request was most likely done.", err=True)
        if check:
            typer.echo("Check the result before you contact the gateway operator:", err=True)
            typer.echo(f"  {check}", err=True)
            if e.label_prefix == "paid-":
                # The CLI sends no label: the gateway names a paid batch
                # paid-<suffix> and a pool batch pool-<depth>-<time>. No depth
                # or TTL: a size preset can win over --depth, and --amount
                # sets the TTL, so neither holds for every invocation.
                typer.echo("Stamps the CLI buys have a label that starts with paid- (most stamps from "
                           "the pool start with pool-). The new one has utilization 0%.", err=True)
            elif e.label_prefix:
                typer.echo(f"In that list, look for the stamp whose label starts with {e.label_prefix}.",
                           err=True)
            if check_note:
                typer.echo(check_note, err=True)
        else:
            typer.echo(f"The {missing} was not received.", err=True)
        if e.idempotency_key:
            # swarm_connect answers it from the stored 2xx result for 24 h and
            # does not settle the new authorization.
            typer.echo("A gateway that supports Idempotency-Key answers a re-run with the same key "
                       "from the first request, without charging again. It returns the first answer, "
                       "which includes the result if a proxy or the connection lost it; if the "
                       "gateway's own answer lacked it, the replay lacks it too:", err=True)
            typer.echo(f"  {_rerun_with_key(e.idempotency_key)}", err=True)
        if check:
            typer.echo("If it did not work, contact the gateway operator with the transaction above.",
                       err=True)
        else:
            typer.echo(f"Otherwise, contact the gateway operator with the transaction above for the "
                       f"{missing}." if e.idempotency_key else
                       f"Contact the gateway operator with the transaction above for the {missing}.",
                       err=True)
        typer.echo("A re-run without the key pays again." if e.idempotency_key
                   else "Re-running pays again.", err=True)
    elif e.settled:
        typer.echo("Contact the gateway operator with the transaction above for the "
                   "result. Re-running pays again.", err=True)
        typer.echo(_ALPHA_REFUND_NOTE, err=True)
    else:
        typer.echo("Do not re-run yet: a re-run signs a new payment and can pay twice.", err=True)
        typer.echo("Check whether the authorization above was used (a USDC transfer "
                   "from the payer to the pay-to address with this nonce):", err=True)
        if link:
            typer.echo(f"  {link}", err=True)
            link = None
        if valid_until:
            typer.echo(f"The authorization can be collected until {valid_until}. If no such "
                       "transfer has appeared by then, it never will, and re-running is safe.",
                       err=True)
        if e.idempotency_key:
            typer.echo("A gateway that supports Idempotency-Key answers a re-run with the same "
                       "key from the first request instead of charging again. To re-run that "
                       "way, put the key before the command:", err=True)
            typer.echo(f"  {_rerun_with_key(e.idempotency_key)}", err=True)
    if link:
        typer.echo(f"  {link}", err=True)
    raise typer.Exit(code=1)


_URL_OPTIONS = ("--gateway-url", "--chain-rpc", "--bee-url")


def _rerun_with_key(key: str) -> str:
    """The command line that repeats this command with an Idempotency-Key.

    --idempotency-key is a global option, so it goes before the subcommand.
    """
    args = list(sys.argv[1:])
    if "--idempotency-key" in args:
        i = args.index("--idempotency-key")
        del args[i:i + 2]
    args = [a for a in args if not a.startswith("--idempotency-key=")]
    # URLs can carry credentials (user:pass@, API keys in RPC URLs): never echo them
    for i, arg in enumerate(args):
        if arg in _URL_OPTIONS and i + 1 < len(args):
            args[i + 1] = "<url>"
        elif arg.split("=", 1)[0] in _URL_OPTIONS and "=" in arg:
            args[i] = arg.split("=", 1)[0] + "=<url>"
    import shlex
    if args and Path(sys.argv[0]).stem == "swarm-prov-upload":
        return "swarm-prov-upload --idempotency-key " + shlex.quote(key) + " " + " ".join(shlex.quote(a) for a in args)
    # Not run from the entry point (e.g. python -m): the arguments may not be ours
    return f"swarm-prov-upload --idempotency-key {shlex.quote(key)} <same command and options>"


def _command_idempotency_key() -> str:
    """This command's Idempotency-Key: --idempotency-key, or one random key per command."""
    if not _x402_session["idempotency_key"]:
        _x402_session["idempotency_key"] = str(uuid.uuid4())
    return _x402_session["idempotency_key"]


def _validated_stamp_id(stamp_id: Optional[str], name: str = "--stamp-id") -> Optional[str]:
    """A stamp ID as 64 hex characters (a 0x prefix is dropped), or exit 1.

    name is the option or argument the error message names.
    """
    if stamp_id is None:
        return None
    stamp_id = file_utils.strip_hex_prefix(stamp_id)
    if not file_utils.is_stamp_id(stamp_id):
        _json_error("invalid_input", f"{name} is not a stamp ID (64 hex characters): {stamp_id!r}")
        typer.secho(f"ERROR: {name} is not a stamp ID (64 hex characters): {stamp_id!r}",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    return stamp_id


def _allowance_refusal(e: Exception) -> Optional[dict]:
    """{"code", "resets_at"} when e comes from a 429 spent pool allowance, else None (#254).

    The gateway answers 429 instead of 402 when paying would not bypass the
    allowance (x402 off, or a testnet). Its code is DAILY_STAMP_ALLOWANCE_*;
    resets_at is read from the top level or from detail and cleaned.
    """
    cause = e.__cause__
    if not isinstance(cause, exceptions.GatewayHTTPError) or cause.status_code != 429:
        return None
    if not (cause.code or "").startswith("DAILY_STAMP_ALLOWANCE_"):
        return None
    resets_at = None
    try:
        body = cause.response.json()
    except (ValueError, AttributeError):
        body = None
    if isinstance(body, dict):
        detail = body.get("detail") if isinstance(body.get("detail"), dict) else {}
        resets_at = body.get("resets_at") or detail.get("resets_at")
    resets_at = _sanitize_gateway_text(str(resets_at), limit=64) if resets_at else None
    return {"code": cause.code, **({"resets_at": resets_at} if resets_at else {})}


def _print_allowance_alternatives(refusal: dict) -> None:
    """The alternatives to a spent pool allowance, on stderr (#254)."""
    typer.echo("Instead, you can:", err=True)
    for way in free_tier_alternatives(refusal["code"], refusal.get("resets_at"),
                                      _backend_config["gateway_url"],
                                      free_tier_used=bool(_backend_config["free_tier"])):
        typer.echo(f"  - {way}", err=True)


def _report_x402_version_unsupported(e: exceptions.X402VersionUnsupportedError):
    """
    Explain a 402 that does not offer the x402 version the protocol setting
    requires (#248, #249), then exit. Auto-pay and --max-pay cannot help; the
    protocol setting can, and the free tier where it gets past the 402.

    The gateway's code, reason and reset time are kept (#139).

    Raises:
        typer.Exit: Always, with code 1.
    """
    def prefixed(text):
        # One prefix: the library's text may already start with "Payment required"
        if text.startswith("Payment required"):
            return text
        return f"Payment not made: {text}" if _x402_config["enabled"] else f"Payment required: {text}"

    offered = getattr(e, "offered_version", None)
    # The gateway's code and reset time stay (#139); --free only where it can help
    extra = {k: v for k, v in (("code", _gw_clean(e.code, limit=64)), ("resets_at", e.resets_at)) if v}
    _json_error("x402_version_unsupported", prefixed(_gw_err(e)), x402_enabled=bool(_x402_config["enabled"]),
                offered_x402_version=offered, x402_protocol=getattr(e, "protocol", None), **extra)
    # The text gives the advice once, below, so the library's own is left out
    typer.secho(f"\nERROR: {prefixed(_gw_err(e.summary or e))}", fg=typer.colors.RED, err=True)
    helps = e.free_tier_helps and not _backend_config.get("free_tier")
    others = (["use --free for the free tier"] if helps else []) + (
        [f"wait until the allowance resets at {e.resets_at}"] if e.resets_at else [])
    if offered in (1, 2):
        typer.echo(f"This gateway takes only x402 v{offered} payments for this request. "
                   f"Use --x402-protocol v{offered} or auto (or X402_PROTOCOL=v{offered} or "
                   "auto).", err=True)
    else:
        typer.echo("Use --x402-protocol auto (or X402_PROTOCOL=auto).", err=True)
    # Right after the protocol advice: the real-money warning names the x402
    # version, not the setting, so it cannot read as the cost of --free or of
    # waiting, which follow (#254)
    typer.echo(paying_instead_warning(_offers_mainnet(e.payment_options),
                                      x402_version=offered if offered in (1, 2) else None,
                                      flag=None), err=True)
    if others:
        typer.echo(f"Or {', or '.join(others)}.", err=True)
    raise typer.Exit(code=1)


def _report_payment_required(e: exceptions.PaymentRequiredError):
    """
    Explain a payment that was not made (declined, over the limit, or x402 off), then exit.

    Raises:
        typer.Exit: Always, with code 1.
    """
    if isinstance(e, exceptions.X402VersionUnsupportedError):
        _report_x402_version_unsupported(e)  # exits (#248, #249)
    # One prefix: with x402 off the library's text already starts with "Payment required"
    _json_error("payment_required", f"Payment not made: {_gw_err(e)}" if _x402_config["enabled"] else
                (_gw_err(e) if _gw_err(e).startswith("Payment required") else f"Payment required: {_gw_err(e)}"),
                x402_enabled=bool(_x402_config["enabled"]),
                **{k: v for k, v in (("code", _gw_clean(getattr(e, "code", None), limit=64)),
                                     ("resets_at", getattr(e, "resets_at", None))) if v})
    # With x402 off and a protocol the 402 does not offer, --x402 alone would
    # be refused: the library names the setting that pays it (#249)
    protocol_hint = getattr(e, "protocol_hint", None)
    x402_flag = f"--x402 {protocol_hint}" if protocol_hint else "--x402"
    if _x402_config["enabled"]:
        typer.secho(f"\nERROR: Payment not made: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        typer.echo("Nothing was signed or paid. For non-interactive use, pass --auto-pay "
                   "with a --max-pay limit that covers the amount.", err=True)
    elif getattr(e, "code", None) or getattr(e, "free_tier_used", False):
        # The gateway's own reason for the 402 (#139): a spent pool allowance,
        # or a request on the free tier that the gateway still refused
        typer.secho("\nERROR: Payment required" + (f" ({_gw_clean(e.code, limit=64)})" if e.code else "")
                    + (f": {_gw_err(e.gateway_message)}" if e.gateway_message else "."),
                    fg=typer.colors.RED, err=True)
        if e.free_tier_helps:
            typer.echo(USE_FREE_TIER, err=True)
            typer.echo(paying_instead_warning(getattr(e, "offers_mainnet", False), x402_flag), err=True)
        else:
            # The free tier is no way forward (#254): never suggest --free
            # again, and name --x402 only with the real-money warning.
            ways = free_tier_alternatives(e.code, e.resets_at, _backend_config["gateway_url"],
                                          free_tier_used=bool(getattr(e, "free_tier_used", False)))
            if ways:
                typer.echo("Instead, you can:", err=True)
                for way in ways:
                    typer.echo(f"  - {way}", err=True)
            typer.echo(paying_instead_warning(getattr(e, "offers_mainnet", False), x402_flag), err=True)
    else:
        typer.secho("\nERROR: Payment required but not completed.", fg=typer.colors.RED, err=True)
        # --free first; --x402 only with the real-money warning (#254)
        typer.echo(USE_FREE_TIER, err=True)
        typer.echo(paying_instead_warning(getattr(e, "offers_mainnet", False), x402_flag), err=True)
    raise typer.Exit(code=1)


def _report_delivered_not_stored(e: exceptions.PaymentDeliveredNotStoredError, action: str,
                                 final_step: bool, final_note: Optional[str] = None,
                                 final_stdout: Optional[List[str]] = None):
    """
    The paid request succeeded and was paid once, but its result cannot be returned.

    Not a failure (#124): exits 0 when it was the command's last step.
    """
    _json_error("delivered_not_stored", f"{action[0].upper() + action[1:]} succeeded and was paid once, "
                "but the gateway could not return its result.", transaction=e.transaction,
                payer=e.payer, idempotency_key=e.idempotency_key)
    typer.secho(f"\n{action[0].upper() + action[1:]} succeeded and was paid once, but the gateway "
                "could not return its result (it was too large to keep for a retry).",
                fg=typer.colors.YELLOW, err=True)
    for name, value in (("Transaction", e.transaction), ("Payer", e.payer),
                        ("Idempotency-Key", e.idempotency_key)):
        if value:
            typer.echo(f"  {name + ':':<17}{value}", err=True)
    if final_step and final_note:
        typer.echo(final_note, err=True)
        for line in final_stdout or ():
            typer.echo(line)
        raise typer.Exit(code=0)
    if final_step:
        _unused_stamp.update(id=None, how=None)  # the upload used it
        typer.echo("No Swarm reference is printed: the gateway could not return it. Ask the "
                   "gateway operator for the result, citing the transaction above. Do not pay "
                   "again.", err=True)
        raise typer.Exit(code=0)
    typer.echo("The stamp exists and is registered to your wallet. Find its ID with:", err=True)
    if e.payer:
        typer.echo(f"  swarm-prov-upload stamps list --wallet {e.payer} --full", err=True)
    typer.echo("then run the command again with --stamp-id <id> instead of buying another.", err=True)
    raise typer.Exit(code=1)


def _gateway_x402_versions(gateway_url: str, verbose: bool = False):
    """The x402 versions the gateway accepts, from its health check (GatewayClient.get_x402_versions)."""
    return GatewayClient(base_url=gateway_url).get_x402_versions(verbose)


def _x402_protocol_or_exit() -> str:
    """The x402 protocol setting (auto, v1 or v2), or exit 1 for an invalid X402_PROTOCOL (#249)."""
    from .core.x402_client import INVALID_PROTOCOL_MESSAGE, parse_protocol

    protocol = parse_protocol(_x402_config.get("protocol"))
    if protocol is None:
        message = f"Invalid X402_PROTOCOL: {INVALID_PROTOCOL_MESSAGE}."
        _json_error("invalid_input", message)
        typer.secho(f"ERROR: {message}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    return protocol


def _auto_pay_limit():
    """The auto-pay limit as an exact Decimal, or None if it is not a finite number of 0 or more (#152)."""
    from .core.gateway_client import parse_auto_pay_limit

    try:
        return parse_auto_pay_limit(_x402_config["max_auto_pay_usd"])
    except ValueError:
        return None


def _format_max_pay(max_pay) -> str:
    """The auto-pay limit as x402 status shows it, without the dollar sign."""
    from decimal import Decimal
    from .core.gateway_client import format_auto_pay_limit

    # Two decimals when they are exact, else as the refusal message shows it
    # (no round(): it fails above 28 digits)
    max_pay_str = format_auto_pay_limit(max_pay)
    if max_pay.adjusted() < 15 and Decimal(f"{max_pay:.2f}") == max_pay:
        max_pay_str = f"{max_pay:.2f}"
    return max_pay_str


def _max_pay_help_default() -> str:
    """The configured auto-pay limit for --help: formatted, or as written if invalid (#144)."""
    max_pay = _auto_pay_limit()
    if max_pay is None:
        return str(_x402_config["max_auto_pay_usd"])
    return _format_max_pay(max_pay)


def _check_auto_pay_limit(source: str) -> None:
    """Exit 1 if the auto-pay limit is not a finite number of 0 or more (#152)."""
    if _auto_pay_limit() is None:
        limit = _x402_config["max_auto_pay_usd"]
        _json_error("invalid_input" if source.startswith("--") else "configuration_error",
                    f"Invalid auto-pay limit {limit!r} from {source}. "
                    "Use a finite number of 0 or more, such as 1.00.")
        typer.secho(f"ERROR: Invalid auto-pay limit {limit!r} from {source}. "
                    "Use a finite number of 0 or more, such as 1.00.",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


def _get_gateway_client_with_x402(gateway_url: str, verbose: bool = False) -> GatewayClient:
    """
    Create a GatewayClient with x402 configuration if enabled.

    Args:
        gateway_url: Gateway URL
        verbose: Verbose mode

    Returns:
        Configured GatewayClient
    """
    if _x402_config["enabled"]:
        # An invalid --max-pay already stopped the command in main().
        _check_auto_pay_limit("X402_MAX_AUTO_PAY_USD")
        network = _x402_network(gateway_url)[0]
        if verbose:
            typer.echo(f"    x402 payments enabled ({network})")

        if is_insecure_gateway_url(gateway_url) and not _backend_config.get("_http_warning_shown"):
            typer.secho(
                f"WARNING: x402 payments over plain http ({_gw_url(gateway_url)}): the payment request "
                "(amount, recipient) can be altered in transit. Use an https gateway URL.",
                fg=typer.colors.YELLOW, err=True,
            )
            _backend_config["_http_warning_shown"] = True

        # The CLI shows its own warning above; the library's would repeat it.
        # Only a limit that was set is passed: the library's built-in one
        # does not allow auto-pay on Base mainnet (#257)
        limit = ({"x402_max_auto_pay_usd": _x402_config["max_auto_pay_usd"]}
                 if _x402_config.get("max_auto_pay_set") else {})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", exceptions.InsecureGatewayWarning)
            return GatewayClient(
                base_url=gateway_url,
                x402_enabled=True,
                x402_network=network,
                x402_auto_pay=_x402_config["auto_pay"],
                **limit,
                x402_payment_callback=_x402_payment_callback,
                x402_on_payment_sent=_record_x402_payment,
                x402_expected_pay_to=_x402_config["expected_pay_to"],
                idempotency_key=_command_idempotency_key(),
                idempotency_key_given=_x402_session["idempotency_key_given"],
                free_tier=_backend_config["free_tier"],
                x402_protocol=_x402_protocol_or_exit(),
            )
    else:
        # No payment: the protocol only picks the price shown for a 402 (#249)
        from .core.x402_client import parse_protocol
        return GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"],
                             x402_protocol=parse_protocol(_x402_config.get("protocol")) or "auto")

@app.command()
def upload(
    file: Annotated[Path, typer.Option(
        ...,
        "--file",
        "-f",
        help="Path to the provenance data file to wrap and upload.",
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        resolve_path=True,
        )
     ],
    provenance_standard: Annotated[Optional[str], typer.Option("--std", help="Identifier for the provenance standard used (optional).")] = None,
    encryption: Annotated[Optional[str], typer.Option("--enc", help="Details about encryption used (optional).")] = None,
    bee_url: Annotated[Optional[str], typer.Option("--bee-url", help="Bee Gateway URL (when backend=local).")] = None,
    stamp_id: Annotated[Optional[str], typer.Option("--stamp-id", "-s", help="Existing stamp ID to reuse (skips stamp purchase).")] = None,
    duration: Annotated[Optional[int], typer.Option("--duration", "-d", help="Stamp validity in hours (min 24, gateway only).")] = None,
    size: Annotated[Optional[str], typer.Option("--size", help="Stamp size preset: 'small', 'medium', 'large' (gateway only).")] = None,
    stamp_depth: Annotated[Optional[int], typer.Option("--depth", help="Postage stamp depth (16-32).")] = None,
    stamp_amount: Annotated[Optional[int], typer.Option("--amount", help="Legacy: PLUR amount (local backend or deprecated).")] = None,
    stamp_check_retries: Annotated[int, typer.Option("--stamp-retries", min=1, help="Number of times to check for stamp usability.")] = 12,
    stamp_check_interval: Annotated[int, typer.Option("--stamp-interval", min=0, help="Seconds to wait between stamp usability checks.")] = 20,
    use_pool: Annotated[bool, typer.Option("--usePool", help="Acquire stamp from pool instead of purchasing (gateway only, faster ~5s vs >1min).")] = False,
    sign: Annotated[Optional[str], typer.Option("--sign", help="Sign document with notary service. Value: 'notary' (gateway only).")] = None,
    owner_proof: Annotated[bool, typer.Option("--owner-proof", help="Upload to a stamp your x402 wallet bought, on the free tier with a signed owner proof instead of a payment. Needs --stamp-id; signs with the x402 key (X402_PRIVATE_KEY).")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output for debugging.")] = False
):
    """
    Hashes, Base64-encodes, wraps, and Uploads a
    provenance data file to Swarm.

    By default purchases a new stamp with 25 hours validity.
    Use --stamp-id to reuse an existing stamp.
    Use --duration to specify validity in hours (min 24).
    Use --size for preset sizes: small, medium, large.
    Use --usePool to acquire from pool (faster, gateway only).
    Use --sign notary to add a notary signature (gateway only).
    Use --owner-proof with --stamp-id to upload to a stamp you bought, without paying again.
    """
    stamp_id = _validated_stamp_id(stamp_id)

    # Determine which backend to use
    use_gateway = _backend_config["backend"] == "gateway"
    gateway_url = _backend_config["gateway_url"]
    local_bee_url = bee_url or _backend_config["bee_url"]
    _check_owner_proof_options(owner_proof, stamp_id, use_gateway, gateway_url)

    # Validate --sign option
    use_signing = False
    if sign:
        if sign.lower() != "notary":
            typer.secho(f"ERROR: Invalid --sign value '{sign}'. Use 'notary'.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        if not use_gateway:
            typer.secho("ERROR: --sign requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        use_signing = True

    # Show warning for local backend
    if not use_gateway:
        _show_local_backend_warning()

    if verbose:
        typer.echo("Verbose mode enabled.")
        typer.echo(f"--> Initial Config:")
        typer.echo(f"    Backend: {_backend_config['backend']}")
        typer.echo(f"    File: {file}")
        if use_gateway:
            typer.echo(f"    Gateway URL: {_gw_url(gateway_url)}")
            if duration:
                typer.echo(f"    Duration: {duration} hours")
            if size:
                typer.echo(f"    Size: {size}")
        else:
            typer.echo(f"    Bee URL: {local_bee_url}")
            if stamp_amount:
                typer.echo(f"    Stamp Amount: {stamp_amount}")
        if stamp_depth:
            typer.echo(f"    Stamp Depth: {stamp_depth}")
        typer.echo(f"    Stamp Check Retries: {stamp_check_retries}")
        typer.echo(f"    Stamp Check Interval: {stamp_check_interval}s")
        if use_pool:
            typer.echo(f"    Use Pool: Yes (acquire from pool instead of purchasing)")
        if use_signing:
            typer.echo(f"    Sign: notary (document will be signed by gateway notary)")
    else:
        typer.echo(f"Processing file: {file.name}...")


    # 1-4. Read file, hash, base64, estimate size
    try:
        raw_content = file_utils.read_file_content(file)
    except Exception as e:
        typer.secho(f"ERROR: Failed reading file '{file.name}': {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    sha256_hash = file_utils.calculate_sha256(raw_content)
    if verbose:
        typer.echo(f"    SHA256 Hash: {sha256_hash}")
    b64_encoded_data = file_utils.base64_encode_data(raw_content)

    try:
       temp_metadata_for_size_calc = metadata_builder.create_provenance_metadata_object(
            base64_data=b64_encoded_data, content_hash=sha256_hash, stamp_id="0"*64,
            provenance_standard=provenance_standard, encryption=encryption )
       payload_to_upload_bytes = metadata_builder.serialize_metadata_to_bytes(temp_metadata_for_size_calc)
       # payload_size = file_utils.get_data_size(payload_to_upload_bytes) # Not strictly needed for user output unless verbose
       # if verbose:
       #     typer.echo(f"    Estimated Metadata Payload Size: {payload_size} bytes")
    except Exception as e:
       typer.secho(f"ERROR: Failed preparing metadata structure: {e}", fg=typer.colors.RED, err=True)
       raise typer.Exit(code=1)

    # 5 & 6. Request postage stamp OR use existing one OR acquire from pool
    used_existing_stamp = False
    acquired_from_pool = False
    if stamp_id:
        # User provided an existing stamp ID
        ignored = [flag for flag, value in (("--usePool", use_pool), ("--size", size), ("--duration", duration),
                                            ("--depth", stamp_depth), ("--amount", stamp_amount)) if value]
        if ignored:
            typer.secho(f"Note: {', '.join(ignored)} ignored with --stamp-id (no stamp is bought).",
                        fg=typer.colors.YELLOW, err=True)
        used_existing_stamp = True
        typer.echo(f"Using existing stamp: {stamp_id}")
    elif use_pool:
        # Acquire stamp from pool (gateway only)
        if not use_gateway:
            typer.secho("ERROR: --usePool requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

        typer.echo(f"Acquiring stamp from pool...")
        if verbose:
            typer.echo(f"    (Size: {size or 'default'}, Depth: {stamp_depth or 'default'} from {_gw_url(gateway_url)})")

        try:
            gw_client = _get_gateway_client_with_x402(gateway_url, verbose)

            # First check pool availability
            available_count = gw_client.get_pool_available_count(size=size, depth=stamp_depth, verbose=verbose)
            if verbose:
                typer.echo(f"    Pool has {available_count} stamps available for requested size/depth")

            if available_count == 0:
                typer.secho("ERROR: No stamps available in pool for requested size/depth.", fg=typer.colors.RED, err=True)
                typer.echo("Try again later, use a different size, or use regular purchase (without --usePool).")
                raise typer.Exit(code=1)

            # Acquire stamp from pool
            acquire_result = gw_client.acquire_stamp_from_pool(size=size, depth=stamp_depth, verbose=verbose)
            stamp_id = acquire_result.batch_id
            acquired_from_pool = True
            _hold_unused_stamp(stamp_id, "acquired from the pool")

            if verbose:
                typer.echo(f"    Stamp ID Received: {stamp_id} (Length: {len(stamp_id)})")
                typer.echo(f"    Depth: {acquire_result.depth}, "
                           f"Size: {_sanitize_gateway_text(acquire_result.size_name) or 'N/A'}")
                if acquire_result.fallback_used:
                    typer.secho(f"    Note: Larger stamp substituted (fallback used)", fg=typer.colors.YELLOW)
            else:
                msg = f"Stamp acquired from pool (ID: {stamp_id})"
                if acquire_result.fallback_used:
                    msg += " [fallback size]"
                typer.echo(msg)

        except exceptions.PoolNotEnabledError:
            typer.secho("ERROR: Stamp pool is not enabled on this gateway.", fg=typer.colors.RED, err=True)
            typer.echo("Use regular purchase (without --usePool) instead.")
            raise typer.Exit(code=1)
        except exceptions.PoolEmptyError as e:
            typer.secho(f"ERROR: {_gw_err(e)}", fg=typer.colors.RED, err=True)
            typer.echo("Try again later, use a different size, or use regular purchase (without --usePool).")
            raise typer.Exit(code=1)
        except exceptions.PoolAcquisitionError as e:
            typer.secho(f"ERROR: {_gw_err(e)}", fg=typer.colors.RED, err=True)
            refusal = _allowance_refusal(e)
            if refusal:
                _print_allowance_alternatives(refusal)
            if e.available_count > 0:
                typer.echo(f"Pool shows {e.available_count} stamps available - this may be a race condition.")
                typer.echo("Try again immediately, or use regular purchase (without --usePool).")
            raise typer.Exit(code=1)
        except exceptions.PaymentRequiredError as e:
            _report_payment_required(e)
        except exceptions.PaymentOutcomeUnknownError as e:
            _report_payment_outcome(e, "the pool stamp acquisition", check=_wallet_stamps_command(e),
                                    missing="batch ID", check_note=_PURCHASE_TIMING_NOTE)
        except typer.Exit:
            # The availability check above already printed its error and chose
            # the exit code; the catch-all would re-report it as an empty
            # "Failed acquiring stamp from pool:" line (#164).
            raise
        except Exception as e:
            typer.secho(f"ERROR: Failed acquiring stamp from pool: {_gw_err(e)}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
    else:
        # Purchase a new stamp
        typer.echo(f"Purchasing postage stamp...")
        if verbose:
            backend_url = gateway_url if use_gateway else local_bee_url
            if use_gateway:
                typer.echo(f"    (Duration: {duration or 'default'}h, Size: {size or 'default'}, Depth: {stamp_depth or 'default'} from {_gw_url(backend_url)})")
            else:
                typer.echo(f"    (Amount: {stamp_amount or config.DEFAULT_POSTAGE_AMOUNT}, Depth: {stamp_depth or config.DEFAULT_POSTAGE_DEPTH} from {_gw_url(backend_url)})")
        try:
            if use_gateway:
                gw_client = _get_gateway_client_with_x402(gateway_url, verbose)
                stamp_id = gw_client.purchase_stamp(
                    duration_hours=duration,
                    size=size,
                    depth=stamp_depth,
                    amount=stamp_amount,  # Legacy fallback
                    verbose=verbose
                )
            else:
                # Local backend still uses amount/depth
                local_amount = stamp_amount or config.DEFAULT_POSTAGE_AMOUNT
                local_depth = stamp_depth or config.DEFAULT_POSTAGE_DEPTH
                stamp_id = swarm_client.purchase_postage_stamp(local_bee_url, local_amount, local_depth, verbose=verbose)
            _hold_unused_stamp(stamp_id, "bought")
            if verbose:
                typer.echo(f"    Stamp ID Received: {stamp_id} (Length: {len(stamp_id)})")
                typer.echo(f"    Stamp ID (lowercase for header): {stamp_id.lower()}")
            else:
                typer.echo(f"Postage stamp purchased (ID: {stamp_id})")

        except exceptions.PaymentRequiredError as e:
            _report_payment_required(e)
        except exceptions.PaymentOutcomeUnknownError as e:
            _report_payment_outcome(e, "the stamp purchase", check=_wallet_stamps_command(e),
                                    missing="batch ID", check_note=_PURCHASE_TIMING_NOTE)
        except exceptions.StampPurchaseError as e:
            typer.secho(f"ERROR: Failed purchasing stamp: {_gw_err(e)}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        except typer.Exit:
            raise  # already reported, e.g. an invalid auto-pay limit (#152)
        except Exception as e:
            typer.secho(f"ERROR: Failed purchasing stamp: {_gw_err(e)}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

    # Poll for stamp existence and usability
    if used_existing_stamp:
        stamp_source = "existing"
    elif acquired_from_pool:
        stamp_source = "pool"
    else:
        stamp_source = "bought"

    def _get_stamp_info():
        if use_gateway:
            gw_client = _get_gateway_client_with_x402(gateway_url, verbose)
            return _gateway_stamp_info(gw_client, stamp_id, verbose)
        return swarm_client.get_stamp_info(local_bee_url, stamp_id, verbose=verbose)

    if owner_proof:
        # Before the stamp check: without a usable key, nothing is sent (#202)
        _check_owner_proof_key_or_exit(_get_gateway_client_with_x402(gateway_url, verbose))

    _wait_for_stamp_usable(stamp_id, _get_stamp_info, stamp_source,
                           stamp_check_retries, stamp_check_interval, verbose)

    # 7. (Final) Construct "Provenance Metadata" JSON object
    final_metadata_obj = metadata_builder.create_provenance_metadata_object(
            base64_data=b64_encoded_data, content_hash=sha256_hash, stamp_id=stamp_id,
            provenance_standard=provenance_standard, encryption=encryption )
    final_payload_bytes = metadata_builder.serialize_metadata_to_bytes(final_metadata_obj)
    if verbose:
        typer.echo(f"    Final Metadata Object created with stamp_id: {final_metadata_obj.stamp_id}")
        typer.echo(f"    Preview of final_payload_bytes (first 100): {final_payload_bytes[:100].decode('utf-8', errors='replace')}...")

    # 8 & 9. Upload "Provenance Metadata" JSON (with optional signing)
    if use_signing:
        typer.echo(f"Uploading data to Swarm with notary signature...")
    else:
        typer.echo(f"Uploading data to Swarm...")
    if verbose:
        typer.echo(f"    (Using stamp_id: {stamp_id.lower()} in header)")

    proof = None
    try:
        if use_gateway:
            gw_client = _get_gateway_client_with_x402(gateway_url, verbose)
            if owner_proof:
                proof = _sign_owner_proof_or_exit(gw_client, stamp_id)
            if use_signing:
                # Upload with notary signing
                result = gw_client.upload_data_with_signing(
                    final_payload_bytes, stamp_id, sign="notary", verbose=verbose, owner_proof=proof
                )
                swarm_ref_hash = result.reference
            else:
                swarm_ref_hash = gw_client.upload_data(final_payload_bytes, stamp_id, verbose=verbose,
                                                       owner_proof=proof)
        else:
            swarm_ref_hash = swarm_client.upload_data(local_bee_url, final_payload_bytes, stamp_id, verbose=verbose)
    except exceptions.NotaryNotEnabledError:
        typer.secho(f"\nERROR: Notary signing is not enabled on this gateway.", fg=typer.colors.RED, err=True)
        typer.echo("Remove --sign option or use a gateway with notary enabled.")
        raise typer.Exit(code=1)
    except exceptions.NotaryNotConfiguredError:
        typer.secho(f"\nERROR: Notary is enabled but not configured on this gateway.", fg=typer.colors.RED, err=True)
        typer.echo("Contact the gateway operator or remove --sign option.")
        raise typer.Exit(code=1)
    except exceptions.InvalidDocumentFormatError as e:
        typer.secho(f"\nERROR: Invalid document format for signing: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    except exceptions.PaymentRequiredError as e:
        if proof is not None:
            _report_owner_proof_payment_required(e)
        _report_payment_required(e)
    except exceptions.PaymentOutcomeUnknownError as e:
        _report_payment_outcome(e, "the upload", final_step=True, missing="Swarm reference")
    except typer.Exit:
        raise  # already reported, e.g. an invalid auto-pay limit (#152)
    except Exception as e:
        _report_owner_access_error(e, proof)
        typer.secho(f"ERROR: Failed uploading data: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    # 10. Display Swarm reference_hash
    _unused_stamp.update(id=None, how=None)  # used: nothing to reuse
    typer.secho(f"\nSUCCESS! Upload complete.", fg=typer.colors.GREEN, bold=True)
    typer.echo("Swarm Reference Hash:")
    typer.secho(f"{swarm_ref_hash}", fg=typer.colors.CYAN)
    _echo_x402_spent()

    # Display signature info if signing was used
    if use_signing:
        _report_upload_signature(gw_client, gateway_url, swarm_ref_hash, verbose,
                                 uploaded=json.loads(final_payload_bytes))


def _gateway_option(gateway_url: Optional[str]) -> str:
    """`--gateway-url <url> ` for a command the user is told to run, or "" for the default gateway.

    Only the scheme, host and port are kept (redact_url): credentials, path
    and query of the URL are never printed.
    """
    if not gateway_url or gateway_url.strip().rstrip("/") == config.GATEWAY_DEFAULT_URL:
        return ""
    base = _gateway_base(gateway_url)
    if base == config.GATEWAY_DEFAULT_URL:
        return ""
    return f"--gateway-url {base} "


def _gateway_base(gateway_url: str) -> str:
    """The gateway URL with only its scheme, host and port (redact_url), or "<url>"."""
    base = redact_url(gateway_url)
    if base.endswith("/" + REDACTED):
        base = base[: -len(REDACTED) - 1]
    base = base.rstrip("/")
    return "<url>" if base == REDACTED else base


def _report_upload_signature(gw_client: GatewayClient, gateway_url: str, reference: str, verbose: bool = False,
                             uploaded: Optional[dict] = None):
    """
    After a signed upload, check the notary signature of the stored record and report it.

    The gateway's upload answer carries no signed document, so the record is
    read back by its reference (a plain GET: no payment, no free-tier request)
    and checked with the same signature check as `download`, always against
    the notary address from the gateway's /notary/info (NOTARY_ADDRESS is
    not used). Prints the signer and time when the signature verifies and the
    record holds the uploaded `data` and `content_hash` (``uploaded``, the
    document that was sent), and a warning otherwise. The upload has
    succeeded either way: this never exits.
    """
    from .core.notary_utils import extract_notary_signature, verify_notary_signature

    def _error_text(e: Exception) -> str:
        # Text from the network: no credentials in URLs, no control or bidi characters
        return _gw_clean(_gw_err(redact_urls(_gw_str(e))), limit=200) or type(e).__name__

    def unconfirmed(reason: str):
        typer.secho(f"\nWARNING: Signature requested, but it could not be confirmed: {reason}",
                    fg=typer.colors.YELLOW, err=True)
        typer.echo(f"The upload itself succeeded. To check the stored record: "
                   f"swarm-prov-upload {_gateway_option(gateway_url)}download {reference} --require-signature",
                   err=True)

    try:
        document = json.loads(gw_client.download_data(reference, verbose=verbose))
    except Exception as e:
        return unconfirmed(f"the stored record could not be read back ({_error_text(e)}).")
    if uploaded is not None and (not isinstance(document, dict) or any(
            document.get(field) != uploaded.get(field) for field in ("data", "content_hash"))):
        return unconfirmed("the stored record does not hold the data that was uploaded.")
    notary_sig = extract_notary_signature(document)
    if notary_sig is None:
        return unconfirmed("the stored record has no notary signature.")
    try:
        expected_address = gw_client.get_notary_info(verbose=verbose).address
    except Exception as e:
        return unconfirmed(f"the gateway's notary address could not be fetched ({_error_text(e)}).")
    if not expected_address:
        return unconfirmed("the gateway reports no notary address.")
    # A signature by the other known Datafund notary is named, with how to
    # accept it with download (#320)
    is_valid, error_msg = verify_notary_signature(
        document, expected_address,
        expected_label="the notary of the gateway you are reading from",
        accept_hint="Pass --notary-address {address} to download to accept it.")
    if not is_valid:
        # error_msg can quote the signer, a value from the stored record
        return unconfirmed("the signature of the stored record was not verified "
                           f"({_sanitize_gateway_text(error_msg, limit=500)}).")

    # Fields of the stored record: control characters removed before printing
    typer.echo("\nSignature added (verified on the stored record):")
    typer.echo(f"  Type:      {_sanitize_gateway_text(notary_sig.get('type')) or 'notary'}")
    typer.echo(f"  Signer:    {_sanitize_gateway_text(notary_sig.get('signer')) or ''} "
               f"(the notary of {_gateway_base(gateway_url)})")
    typer.echo(f"  Timestamp: {_sanitize_gateway_text(notary_sig.get('timestamp')) or 'N/A'}")
    if verbose:
        typer.echo(f"  Data hash: {_sanitize_gateway_text(notary_sig.get('data_hash')) or 'N/A'}")
        hashed_fields = _sanitize_gateway_text(notary_sig.get("hashed_fields"), limit=200)
        if hashed_fields:
            typer.echo(f"  Hashed fields: {hashed_fields}")
        msg_format = _sanitize_gateway_text(notary_sig.get("signed_message_format"), limit=200)
        if msg_format:
            typer.echo(f"  Message format: {msg_format}")


# --- Owner proofs (#202) ---

def _owner_proof_option_error(error: str, message: str) -> NoReturn:
    _json_error(error, message)
    typer.secho(f"ERROR: {message}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


def _check_owner_proof_options(owner_proof: bool, stamp_id: Optional[str], use_gateway: bool,
                               gateway_url: str) -> None:
    """Exit 1 before any request when --owner-proof cannot be used."""
    if not owner_proof:
        return
    if not use_gateway:
        _owner_proof_option_error("configuration_error",
                                  "--owner-proof requires the gateway backend. Use --backend gateway")
    if not stamp_id:
        _owner_proof_option_error("invalid_input",
                                  "--owner-proof requires --stamp-id: it proves that you own an existing stamp.")
    if is_insecure_gateway_url(gateway_url):
        _owner_proof_option_error(
            "configuration_error",
            f"--owner-proof is not sent over plain http ({redact_urls(gateway_url)}): anyone on the "
            "way could use the proof. Use an https gateway URL.")


def _owner_proof_key_error(e: exceptions.OwnerProofError) -> NoReturn:
    if e.install:
        _json_error("missing_dependencies", str(e), install=e.install)
    else:
        _json_error("configuration_error", str(e))
    typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


def _check_owner_proof_key_or_exit(gw_client: GatewayClient) -> None:
    """Find and check the x402 key before the first request, or exit 1 (#202).

    Nothing is signed here: the proof is signed just before the upload, so its
    5-minute window starts as late as possible.
    """
    try:
        gw_client.owner_proof_signer()
    except exceptions.OwnerProofError as e:
        _owner_proof_key_error(e)


def _sign_owner_proof_or_exit(gw_client: GatewayClient, stamp_id: str):
    """Sign the owner proof for this upload with the x402 key, or exit 1."""
    try:
        proof = gw_client.sign_owner_proof(stamp_id)
    except exceptions.OwnerProofError as e:
        _owner_proof_key_error(e)
    typer.echo(f"Signed an owner proof with the x402 wallet {proof.signer}.")
    if _x402_config["enabled"]:
        typer.echo("The upload goes on the free tier with the owner proof, so nothing is paid for it "
                   "(--x402 is not used for this upload).")
    return proof


def _gateway_clock_offset(response) -> str:
    """ " (the gateway's clock is about N s ahead of ...)" from the Date header, or ""."""
    from email.utils import parsedate_to_datetime

    try:
        offset = parsedate_to_datetime(response.headers.get("Date")).timestamp() - time.time()
    except (AttributeError, TypeError, ValueError, IndexError, OverflowError):
        return ""
    if abs(offset) < 5:
        return ""
    direction = "ahead of" if offset > 0 else "behind"
    return f" (the gateway's clock is about {abs(offset):.0f} s {direction} this computer's)"


def _report_owner_proof_payment_required(e: exceptions.PaymentRequiredError) -> NoReturn:
    """A 402 to an owner-proof upload: the free tier was refused; nothing was signed or paid."""
    message = f"The gateway asked for a payment for the owner-proof upload. {_gw_err(e)}"
    _json_error("payment_required", message, x402_enabled=bool(_x402_config["enabled"]))
    typer.secho(f"\nERROR: {message}", fg=typer.colors.RED, err=True)
    # --x402 only with the real-money warning, on the same line (#254)
    typer.echo("No payment was signed or made. To pay for the upload from the wallet that owns the "
               "stamp, run the command with --x402 and without --owner-proof. "
               + paying_instead_warning(getattr(e, "offers_mainnet", False), None), err=True)
    raise typer.Exit(code=1)


def _gateway_error_fields(e: Exception) -> dict:
    """{"code", "status"} of an HTTP error answer behind e, for a JSON error document; {} for other errors.

    `status` comes from any requests HTTPError with a response, also a page
    the gateway did not write (a proxy's 502) or a refused redirect. `code`
    is included only when the gateway sent one (GatewayHTTPError).
    """
    import requests

    cause = e if isinstance(e, requests.exceptions.HTTPError) else e.__cause__
    if not isinstance(cause, requests.exceptions.HTTPError) or cause.response is None:
        return {}
    code = cause.code if isinstance(cause, exceptions.GatewayHTTPError) else None
    fields = {"code": code} if code else {}
    fields["status"] = cause.response.status_code
    return fields


def _report_owner_access_error(e: Exception, proof) -> None:
    """Report 401 OWNER_PROOF_INVALID and 403 STAMP_OWNERSHIP_DENIED of an upload, then exit 1.

    Returns without output for any other error. proof is the OwnerProof
    sent, or None when the upload had none.
    """
    cause = e if isinstance(e, exceptions.GatewayHTTPError) else e.__cause__
    if not isinstance(cause, exceptions.GatewayHTTPError):
        return
    message = (cause.gateway_message or "").lower()
    if cause.code == "OWNER_PROOF_INVALID" and proof is not None:
        headline = "Owner proof refused"
        if "stale or in the future" in message:
            hint = ("Check this computer's clock: the gateway accepts an owner proof only within 5 "
                    "minutes of its own clock" + _gateway_clock_offset(cause.response) + ". The proof "
                    "is signed just before the upload, so an upload that takes longer can also pass the window.")
        elif "already been used" in message or "restarted" in message or "in use" in message:
            hint = "Run the command again: it signs a new owner proof."
        else:
            # A proof signed with the wrong key is still valid and gets 403, so a
            # 401 here means the gateway could not read the X-Owner-* headers.
            hint = ("The gateway could not read the owner proof: something between this computer and "
                    "the gateway (for example a proxy) may have changed or dropped the X-Owner-Timestamp "
                    "and X-Owner-Signature headers. Run the command again to sign a new owner proof.")
    elif cause.code == "STAMP_OWNERSHIP_DENIED":
        # The reason is one of swarm_connect's check_access refusals
        headline = "Upload refused"
        unpaid = _backend_config["free_tier"] or not _x402_config["enabled"]
        if "gateway pool" in message:
            hint = ("This stamp is in the gateway's pool and belongs to no one yet, so nobody can "
                    "upload to it directly. Take a stamp from the pool with --usePool (instead of "
                    "--stamp-id): it then belongs to you.")
        elif "not registered" in message:
            hint = ("No wallet owns this stamp on this gateway, for example because it expired or was "
                    "bought through another gateway. Use a stamp this gateway lists for your wallet "
                    "(swarm-prov-upload stamps list --wallet <address>), or buy a new one.")
        elif "stamp owned by" in message and proof is not None:
            hint = (f"The x402 wallet {proof.signer} does not own this stamp. A stamp belongs to the "
                    "wallet that paid for it: set the x402 key of that wallet.")
        elif "stamp owned by" in message and unpaid:
            hint = ("If your x402 wallet bought this stamp, add --owner-proof to upload to it on the "
                    "free tier with a signed owner proof.")
        elif proof is not None:
            hint = (f"The gateway refused this stamp for the x402 wallet {proof.signer}; "
                    "its message above gives the reason.")
        else:
            return
    else:
        return
    text = f"{headline}: {_gw_err(redact_urls(str(cause)))}"
    _json_error("upload_failed", text, step="upload", code=cause.code, status=cause.status_code, hint=hint)
    typer.secho(f"ERROR: {text}", fg=typer.colors.RED, err=True)
    typer.echo(hint, err=True)
    raise typer.Exit(code=1)


_ETH_ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")


def _verify_against_reference(bee_url: str, reference: str, content: bytes, verbose: bool = False) -> bool:
    """
    Check downloaded bytes against the reference from the Bee node's raw chunks.

    Returns:
        True when verified.

    Raises:
        typer.Exit: With code 1 when the content does not match or cannot be verified.
    """
    from .core import swarm_verify
    from .core.swarm_verify import verify_content

    fetched = [0]
    if len(content) > 1024 * 1024:
        hint = ""
        if swarm_verify.keccak256 is swarm_verify._keccak256_pure:
            hint = ' (slow without a native hash library: pip install pycryptodome)'
        typer.echo(f"  {len(content) // 1024} KB: about {len(content) // 4096 + 1} chunks to fetch and check{hint}")

    def fetch(address: str) -> bytes:
        fetched[0] += 1
        return swarm_client.get_chunk(bee_url, address, verbose=verbose)

    typer.echo("Checking the content against the Swarm reference...")
    try:
        verify_content(fetch, reference, content)
    except Exception as e:  # any failure (including malformed input) means "not verified"
        typer.secho(f"ERROR: The content could not be verified against the reference: {_gw_err(e)}",
                    fg=typer.colors.RED, err=True)
        typer.echo("Nothing was saved. Use --no-verify-reference to download without this check.", err=True)
        raise typer.Exit(code=1)
    typer.secho(f"  Reference: ✓ content matches ({fetched[0]} chunks checked)", fg=typer.colors.GREEN)
    return True


def _verify_download_signature(raw_document: dict, gateway_url: Optional[str],
                               notary_address: Optional[str], require_signature: bool,
                               verbose: bool = False) -> Optional[str]:
    """
    Check a downloaded document's notary signature; exit 1 unless it verifies.

    Returns:
        Where the trusted signer came from when a signature verified:
        "pinned", or the URL of the gateway whose notary address was used.
        None for an unsigned document.

    A document without a signature passes unless require_signature is set.
    The expected signer is notary_address if given (pinned), otherwise the
    notary address of the gateway that served the document.

    Raises:
        typer.Exit: With code 1 when the signature is missing (and required),
            cannot be checked, or does not verify.
    """
    from .core.notary_utils import (
        extract_notary_signature, malformed_signatures_reason, verify_notary_signature,
    )

    def fail(message: str, hint: Optional[str] = None):
        typer.secho(f"ERROR: {message}", fg=typer.colors.RED, err=True)
        if hint:
            typer.echo(hint, err=True)
        raise typer.Exit(code=1)

    # A pin is checked even for an unsigned document: a typo must not wait
    # for the first signed one to show up.
    if notary_address:
        notary_address = notary_address.strip()
        if not _ETH_ADDRESS_RE.fullmatch(notary_address):
            fail(f"--notary-address / NOTARY_ADDRESS is not an address: {notary_address!r}")

    malformed = malformed_signatures_reason(raw_document)
    if malformed:
        fail(f"The document's signatures cannot be checked: {malformed}.",
             "Use --no-verify to download without checking the signature.")

    notary_sig = extract_notary_signature(raw_document)
    if notary_sig is None:
        if require_signature:
            fail("The document has no notary signature (--require-signature).")
        if verbose:
            typer.echo("\nNo notary signatures found in document.")
        return None

    typer.echo("\nSignature Verification:")
    typer.echo("-" * 50)
    try:
        import eth_account  # noqa: F401
    except ImportError:
        fail("Cannot verify the notary signature: eth-account is not installed.",
             f"Install it with: {INSTALL_ETH_ACCOUNT} (or use --no-verify to skip).")

    if notary_address:
        expected_address, source = notary_address, "pinned"
    elif gateway_url:
        try:
            gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
            expected_address = gw_client.get_notary_info(verbose=verbose).address
        except exceptions.NotaryNotEnabledError:
            expected_address = None
        except Exception as e:
            fail("Could not fetch the gateway's notary address: "
                 f"{_gw_clean(_gw_err(e), limit=500) or type(e).__name__}",
                 "Pin it with --notary-address (or NOTARY_ADDRESS), or use --no-verify to skip.")
        source = f"from {_gw_url(gateway_url)}"
    else:
        expected_address = None
    if not expected_address:
        fail("Cannot verify the notary signature: no expected notary address.",
             "Pin it with --notary-address (or NOTARY_ADDRESS), or use --no-verify to skip.")

    # Fields of the record and the gateway's address: control characters
    # removed before printing (#276)
    typer.echo(f"  Type:      {_sanitize_gateway_text(notary_sig.get('type')) or 'unknown'}")
    typer.echo(f"  Signer:    {_sanitize_gateway_text(notary_sig.get('signer')) or ''}")
    typer.echo(f"  Expected:  {_sanitize_gateway_text(expected_address) or ''} ({source})")
    typer.echo(f"  Timestamp: {_sanitize_gateway_text(notary_sig.get('timestamp')) or 'unknown'}")
    if verbose:
        hashed_fields = _sanitize_gateway_text(notary_sig.get("hashed_fields"), limit=200)
        if hashed_fields:
            typer.echo(f"  Hashed fields: {hashed_fields}")
        msg_format = _sanitize_gateway_text(notary_sig.get("signed_message_format"), limit=200)
        if msg_format:
            typer.echo(f"  Message format: {msg_format}")

    # A signature by the other known Datafund notary is named, with how to
    # accept it (#320)
    is_valid, error_msg = verify_notary_signature(
        raw_document, expected_address,
        expected_label=("the notary set in --notary-address / NOTARY_ADDRESS" if source == "pinned"
                        else "the notary of the gateway you are reading from"),
        accept_hint="Set --notary-address to {address} to accept it.")
    if not is_valid:
        # error_msg can quote the signer, a value from the record
        typer.secho(f"  Signature: ✗ FAILED - {_sanitize_gateway_text(error_msg, limit=500) or ''}",
                    fg=typer.colors.RED)
        fail("Notary signature verification failed; nothing was saved.",
             "Use --no-verify to download without checking the signature.")
    typer.secho("  Signature: ✓ Verified", fg=typer.colors.GREEN)
    return "pinned" if source == "pinned" else gateway_url


@app.command()
def download(
    swarm_hash: Annotated[str, typer.Argument(help="Swarm reference hash of the Provenance Metadata to download.")],
    output_dir: Annotated[Path, typer.Option(
        "--output-dir", "-o",
        help="Directory to save the downloaded files.",
        file_okay=False,
        dir_okay=True,
        writable=True,
        resolve_path=True,
        default_factory=lambda: Path.cwd()  # Default to current working directory
    )],
    bee_url: Annotated[Optional[str], typer.Option("--bee-url", help="Bee Gateway URL (when backend=local).")] = None,
    no_verify: Annotated[bool, typer.Option("--no-verify", help="Skip notary signature verification.")] = False,
    verify_flag: Annotated[bool, typer.Option("--verify", help="Verify notary signature (default, kept for backward compatibility).", hidden=True)] = False,
    require_signature: Annotated[bool, typer.Option("--require-signature", help="Fail (exit 1) if the document has no notary signature.")] = False,
    notary_address: Annotated[Optional[str], typer.Option(
        "--notary-address", envvar="NOTARY_ADDRESS", show_envvar=True,
        help="Expected notary signer address. Without it the address is taken from the gateway that served the document.",
    )] = None,
    strict: Annotated[bool, typer.Option("--strict", help="Same as --require-signature (a failed signature always fails).", hidden=True)] = False,
    verify_reference: Annotated[Optional[bool], typer.Option(
        "--verify-reference/--no-verify-reference",
        help="Check the content against the Swarm reference, chunk by chunk (local backend; on by default there).",
        show_default=False,
    )] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output for debugging.")] = False
):
    """
    Downloads Provenance Metadata from Swarm, decodes the wrapped data,
    checks it against the document's own content hash (and notary
    signature), and saves both files.

    Both record formats are read. A base64 record (string `data`, what this
    CLI uploads) is decoded and saved as its original bytes. A raw record
    (`data` as a JSON value, what the SDK uploads with raw: true) is checked
    and saved as the canonical JSON of `data`, the bytes its content_hash is
    the SHA-256 of.

    On the local backend the content is also checked against the Swarm
    reference, chunk by chunk (--no-verify-reference skips it). The gateway
    backend cannot do that check: the gateway that serves the content is
    trusted for it.

    Notary signatures are verified by default when present, and a signature
    that does not verify fails the download (exit 1).
    Use --require-signature to also fail when there is no signature,
    --notary-address (or NOTARY_ADDRESS) to pin the expected signer, and
    --no-verify to skip verification.
    """
    verify = not no_verify
    if no_verify and (require_signature or strict):
        typer.secho("ERROR: --no-verify cannot be combined with --require-signature or --strict.",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    # The reference names the output files and goes into the URL path: a value
    # such as "../x" would write outside --output-dir (#132). Chain output
    # prints hashes with 0x, so that prefix is accepted and dropped.
    swarm_hash = file_utils.strip_hex_prefix(swarm_hash)
    if not file_utils.is_swarm_reference(swarm_hash):
        typer.secho(f"ERROR: Not a Swarm reference (64 or 128 hex characters): {swarm_hash!r}",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    # Determine which backend to use
    use_gateway = _backend_config["backend"] == "gateway"
    gateway_url = _backend_config["gateway_url"]
    local_bee_url = bee_url or _backend_config["bee_url"]

    # Show warning for local backend
    if not use_gateway:
        _show_local_backend_warning()

    if verbose:
        typer.echo("Verbose mode enabled.")
        typer.echo(f"--> Initial Config for Download:")
        typer.echo(f"    Backend: {_backend_config['backend']}")
        typer.echo(f"    Swarm Hash: {swarm_hash}")
        typer.echo(f"    Output Directory: {output_dir}")
        if use_gateway:
            typer.echo(f"    Gateway URL: {_gw_url(gateway_url)}")
        else:
            typer.echo(f"    Bee URL: {local_bee_url}")
    else:
        typer.echo(f"Downloading data for Swarm hash: {swarm_hash[:12]}...")

    # 1 & 2. Request and retrieve data (Provenance Metadata JSON bytes)
    backend_url = gateway_url if use_gateway else local_bee_url
    typer.echo(f"Fetching metadata from Swarm via {_gw_url(backend_url)}...")
    try:
        if use_gateway:
            gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
            metadata_bytes = gw_client.download_data(swarm_hash, verbose=verbose)
        else:
            metadata_bytes = swarm_client.download_data_from_swarm(local_bee_url, swarm_hash, verbose=verbose)
        if verbose:
            typer.echo(f"    Successfully fetched {len(metadata_bytes)} bytes of metadata.")
    except FileNotFoundError as e:
        typer.secho(f"ERROR: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    except Exception as e:
        typer.secho(f"ERROR: Failed fetching metadata from Swarm: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    # 2.5 Check the content against the reference (#134). Only a Bee node
    # serves the raw chunks this needs; the gateway does not (yet).
    reference_verified = False
    # An explicit --verify-reference that cannot be honoured fails: a script
    # asking for the check must not be told "done" when it never ran.
    cannot = None
    if use_gateway:
        cannot = "the gateway does not serve the chunks it needs (use --backend local)"
    elif len(swarm_hash) != 64:
        cannot = "encrypted references cannot be checked against their content"
    if cannot and verify_reference:
        typer.secho(f"ERROR: --verify-reference: {cannot}. Nothing was saved.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    if cannot and not use_gateway and verify_reference is None:
        typer.secho(f"Note: {cannot}; skipping the reference check.", fg=typer.colors.YELLOW, err=True)
    if not cannot and verify_reference is not False:
        reference_verified = _verify_against_reference(local_bee_url, swarm_hash, metadata_bytes, verbose)

    # 3. Deserialize fetched data to "Provenance Metadata" JSON object.
    # String `data` is a base64 record (or a raw record holding a string, told
    # apart by its hash below); any other JSON value is a raw record (#171).
    try:
        metadata_str = metadata_bytes.decode('utf-8')
        parsed_document = json.loads(metadata_str)
        is_raw_value = (isinstance(parsed_document, dict) and "data" in parsed_document
                        and not isinstance(parsed_document["data"], str))
        metadata_model = RawProvenanceMetadata if is_raw_value else ProvenanceMetadata
        provenance_metadata_obj = metadata_model.model_validate(parsed_document)
        if verbose:
            typer.echo("    Successfully parsed metadata JSON.")
            # typer.echo(f"    Parsed Metadata: {provenance_metadata_obj.model_dump(exclude={'data'})}") # Exclude large data field
    except (json.JSONDecodeError, ValidationError) as e: # Catch Pydantic validation errors too
        typer.secho(f"ERROR: Fetched data is not valid Provenance Metadata JSON: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        # Optionally save the invalid data for inspection
        try:
            invalid_data_path = output_dir / f"{swarm_hash}.invalid_metadata.txt"
            file_utils.save_bytes_to_file(invalid_data_path, metadata_bytes)
            typer.echo(f"    Saved invalid data to: {invalid_data_path}")
        except Exception as save_e:
            typer.echo(f"    Could not save invalid data: {save_e}")
        raise typer.Exit(code=1)
    except Exception as e: # Catch other unexpected errors
        typer.secho(f"ERROR: Unexpected error parsing metadata: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


    # 4. Validate expected JSON structure (Pydantic does this on parsing)
    #    and check for essential fields if not using Pydantic or for extra safety.
    #    Pydantic model already ensures 'data' and 'content_hash' exist if parsing succeeds.

    # 4.5 Verify the notary signature. A failed check fails the download (#135).
    raw_document = parsed_document
    signature_source = None
    if verify:
        signature_source = _verify_download_signature(
            raw_document,
            gateway_url=gateway_url if use_gateway else None,
            notary_address=notary_address,
            require_signature=require_signature or strict,
            verbose=verbose,
        )

    # 5-7. The content bytes and their SHA-256. A base64 record's content is
    # its decoded data; a raw record's is the canonical JSON of `data` (#171).
    from .core.notary_utils import canonical_json_bytes
    expected_content_hash = provenance_metadata_obj.content_hash
    record_format = "raw"
    if not is_raw_value:
        b64_encoded_original_data = provenance_metadata_obj.data
        if verbose:
            typer.echo(f"    Extracted Base64 data (first 50 chars): {b64_encoded_original_data[:50]}...")
        try:
            raw_provenance_bytes = file_utils.base64_decode_data(b64_encoded_original_data)
            decode_error = None
            if verbose:
                typer.echo(f"    Successfully Base64 decoded {len(raw_provenance_bytes)} bytes of original data.")
        except ValueError as e:
            raw_provenance_bytes, decode_error = None, e
        # A string is base64 when the decoded bytes match content_hash, and a
        # raw record holding a JSON string when the string's canonical JSON
        # does. Both cannot match: that would be a SHA-256 collision.
        if (raw_provenance_bytes is not None
                and file_utils.calculate_sha256(raw_provenance_bytes) == expected_content_hash):
            record_format = "base64"
        elif file_utils.calculate_sha256(canonical_json_bytes(b64_encoded_original_data)) != expected_content_hash:
            record_format = "base64"
            if decode_error is not None:
                typer.secho(f"ERROR: Failed to Base64 decode data from metadata: {decode_error}", fg=typer.colors.RED, err=True)
                raise typer.Exit(code=1)
    if record_format == "raw":
        try:
            raw_provenance_bytes = canonical_json_bytes(provenance_metadata_obj.data)
        except (RecursionError, ValueError) as e:
            typer.secho(f"ERROR: The document's data cannot be written as canonical JSON: {e}",
                        fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        if verbose:
            typer.echo(f"    Raw JSON record: canonical JSON of data is {len(raw_provenance_bytes)} bytes.")

    calculated_content_hash = file_utils.calculate_sha256(raw_provenance_bytes)
    if verbose:
        typer.echo(f"    Calculated SHA256 of {'decoded data' if record_format == 'base64' else 'canonical JSON of data'}: {calculated_content_hash}")

    # 8. Expected hash
    if verbose:
        typer.echo(f"    Expected SHA256 from metadata:    {expected_content_hash}")

    # Perform verification and save files
    output_dir.mkdir(parents=True, exist_ok=True) # Ensure output directory exists

    # 10. Save "Provenance Metadata" JSON
    metadata_filename = f"{swarm_hash}.meta.json"
    metadata_filepath = output_dir / metadata_filename
    try:
        # Save the document as downloaded (pretty-printed), so fields the model
        # does not know, such as `signatures`, are kept and can be
        # re-verified later with `notary verify` (#135)
        saved = json.dumps(raw_document, indent=2)
        file_utils.save_bytes_to_file(metadata_filepath, saved.encode('utf-8'))
        typer.echo(f"Provenance metadata saved to: {metadata_filepath}")
    except Exception as e:
        typer.secho(f"ERROR: Failed to save metadata file: {e}", fg=typer.colors.RED, err=True)
        # Continue to try and save data if verification passes, or decide to exit

    # 9. Verification
    if calculated_content_hash == expected_content_hash:
        # Both values come from the same response: this shows the document is
        # internally consistent, not that it is the content of the requested
        # reference (#134). Say exactly that.
        typer.secho("Content hash matches the document's content_hash.", fg=typer.colors.GREEN)
        # 11. Save decoded raw_provenance_bytes
        data_filename = f"{swarm_hash}.data"
        data_filepath = output_dir / data_filename
        try:
            file_utils.save_bytes_to_file(data_filepath, raw_provenance_bytes)
            typer.echo(f"Decoded provenance data saved to: {data_filepath}")
            typer.secho("\nDownload complete.", fg=typer.colors.GREEN, bold=True)
            if signature_source == "pinned":
                typer.echo("The data is signed by the pinned notary.")
            elif signature_source:
                typer.echo(f"The data is signed by the notary of the gateway it came from ({_gw_url(signature_source)}).")
            if reference_verified:
                typer.echo("The content was checked against the Swarm reference, chunk by chunk.")
            else:
                served_by = "the gateway that served it" if use_gateway else "your Bee node"
                # A notary signature covers the data only: the notary signs what
                # any uploader sends, so it does not tie data to this reference.
                typer.echo(f"Note: the content is not checked against the Swarm reference itself; {served_by} "
                           "is trusted for that. A notary signature, even a pinned one, shows only that the "
                           "notary signed this data, not that it is the content of this reference.")
        except Exception as e:
            typer.secho(f"ERROR: Failed to save decoded data file: {e}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
    else:
        typer.secho("ERROR: Content hash mismatch: the document's data does not match its content_hash.",
                    fg=typer.colors.RED, bold=True)
        typer.echo(f"  Calculated hash: {calculated_content_hash}")
        typer.echo(f"  Expected hash:   {expected_content_hash}")
        if not is_raw_value:
            typer.echo("  The string data was checked both as base64 and as a JSON string (a raw record); "
                       "neither matches.")
        # Optionally save the (unverified) decoded data with a warning filename
        unverified_data_filename = f"{swarm_hash}.UNVERIFIED.data"
        unverified_data_filepath = output_dir / unverified_data_filename
        try:
            file_utils.save_bytes_to_file(unverified_data_filepath, raw_provenance_bytes)
            typer.echo(f"Decoded (but UNVERIFIED) data saved to: {unverified_data_filepath}")
        except Exception as e:
            typer.echo(f"Could not save unverified data: {e}")
        raise typer.Exit(code=1)


@app.command("upload-collection")
@_upload_collection_command
def upload_collection(
    directory: Annotated[str, typer.Argument(help="Path to the directory to upload as a collection.")],
    provenance_standard: Annotated[Optional[str], typer.Option("--std", help="Identifier for the provenance standard used (optional).")] = None,
    duration: Annotated[Optional[int], typer.Option("--duration", "-d", help="Stamp validity in hours (min 24, gateway only).")] = None,
    size: Annotated[Optional[str], typer.Option("--size", help="Stamp size preset: 'small', 'medium', 'large' (gateway only).")] = None,
    stamp_id: Annotated[Optional[str], typer.Option("--stamp-id", "-s", help="Existing stamp ID to reuse (skips stamp purchase).")] = None,
    use_pool: Annotated[bool, typer.Option("--usePool", help="Acquire stamp from pool instead of purchasing (faster ~5s vs >1min).")] = False,
    deferred: Annotated[bool, typer.Option("--deferred", help="Use deferred upload mode.")] = False,
    redundancy: Annotated[Optional[int], typer.Option("--redundancy", min=0, max=4, help="Erasure coding level 0-4 (0 none, 1 medium, 2 strong, 3 insane, 4 paranoid). Default: the gateway's default, level 2.")] = None,
    stamp_check_retries: Annotated[int, typer.Option("--stamp-retries", min=1, help="Number of times to check for stamp usability.")] = 12,
    stamp_check_interval: Annotated[int, typer.Option("--stamp-interval", min=0, help="Seconds to wait between stamp usability checks.")] = 20,
    output_json: Annotated[bool, typer.Option("--json", help="Output result as JSON.")] = False,
    owner_proof: Annotated[bool, typer.Option("--owner-proof", help="Upload to a stamp your x402 wallet bought, on the free tier with a signed owner proof instead of a payment. Needs --stamp-id; signs with the x402 key (X402_PRIVATE_KEY).")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output for debugging.")] = False,
):
    """Upload a directory as a Swarm manifest (collection).

    Creates a TAR archive from the directory and uploads it to the gateway
    as a Swarm manifest. Files are accessible via path-based URLs:
    bzz/<reference>/path/to/file

    Gateway only — local Bee backend is not supported for manifest uploads.
    """
    import tempfile

    stamp_id = _validated_stamp_id(stamp_id)

    # Gateway-only check
    if _backend_config["backend"] != "gateway":
        _json_error("configuration_error", "'upload-collection' requires gateway backend. Use --backend gateway")
        typer.secho(
            "ERROR: 'upload-collection' requires gateway backend. Use --backend gateway",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=1)
    _check_owner_proof_options(owner_proof, stamp_id, True, _backend_config["gateway_url"])

    # Validate directory
    dir_path = Path(directory).resolve()
    if not dir_path.is_dir():
        _json_error("invalid_input", f"Not a directory: {directory}")
        typer.secho(f"ERROR: Not a directory: {directory}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    # Check non-empty
    all_files = [f for f in dir_path.rglob("*") if f.is_file()]
    if not all_files:
        _json_error("invalid_input", f"Directory is empty: {directory}")
        typer.secho(f"ERROR: Directory is empty: {directory}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]

    if verbose:
        typer.echo("Verbose mode enabled.")
        typer.echo(f"--> Collection Upload Config:")
        typer.echo(f"    Directory: {dir_path}")
        typer.echo(f"    Gateway URL: {_gw_url(gateway_url)}")
        typer.echo(f"    File count: {len(all_files)}")
        if duration:
            typer.echo(f"    Duration: {duration} hours")
        if size:
            typer.echo(f"    Size: {size}")
        if deferred:
            typer.echo(f"    Deferred: Yes")
        if redundancy is not None:
            typer.echo(f"    Redundancy level: {redundancy}")
    else:
        typer.echo(f"Processing directory: {dir_path.name}/ ({len(all_files)} files)...")

    # Scan directory: per-file hashes
    try:
        collection_hash, file_infos = file_utils.calculate_directory_hash_and_files(dir_path)
    except ValueError as e:
        _json_error("invalid_input", str(e))
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    except OSError as e:  # for example a file that cannot be read
        _json_error("upload_failed", f"Failed reading the directory: {redact_urls(str(e))}", step="scan")
        typer.secho(f"ERROR: Failed reading the directory: {redact_urls(str(e))}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    total_size = sum(f["size"] for f in file_infos)

    if verbose:
        typer.echo(f"    Collection hash: {collection_hash}")
        typer.echo(f"    Total size: {total_size} bytes")
        for fi in file_infos:
            typer.echo(f"    File: {fi['path']} ({fi['size']} bytes) hash={fi['content_hash'][:16]}...")

    # Create TAR in temp directory
    tmp_dir = None
    try:
        try:
            tmp_dir = tempfile.mkdtemp()
            tar_path = Path(tmp_dir) / "collection.tar"
            file_utils.create_tar_from_directory(dir_path, tar_path)
            tar_size = tar_path.stat().st_size
            if verbose:
                typer.echo(f"    TAR archive created: {tar_size} bytes")
        except (ValueError, OSError) as e:
            _json_error("upload_failed", f"Failed creating TAR archive: {redact_urls(str(e))}", step="archive")
            typer.secho(f"ERROR: Failed creating TAR archive: {redact_urls(str(e))}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

        # Acquire stamp
        stamp_source = "existing" if stamp_id else ("pool" if use_pool else "bought")
        try:
            gw_client = _get_gateway_client_with_x402(gateway_url, verbose)

            if stamp_id:
                ignored = [flag for flag, value in (("--usePool", use_pool), ("--size", size),
                                                    ("--duration", duration)) if value]
                if ignored:
                    typer.secho(f"Note: {', '.join(ignored)} ignored with --stamp-id (no stamp is bought).",
                                fg=typer.colors.YELLOW, err=True)
                typer.echo(f"Using existing stamp: {stamp_id}")
            elif use_pool:
                typer.echo("Acquiring stamp from pool...")
                acquire_result = gw_client.acquire_stamp_from_pool(size=size, verbose=verbose)
                stamp_id = acquire_result.batch_id
                _hold_unused_stamp(stamp_id, "acquired from the pool")
                msg = f"Stamp acquired from pool (ID: {stamp_id})"
                if acquire_result.fallback_used:
                    msg += " [fallback size]"
                typer.echo(msg)
            else:
                typer.echo("Purchasing postage stamp...")
                stamp_id = gw_client.purchase_stamp(
                    duration_hours=duration,
                    size=size,
                    verbose=verbose,
                )
                _hold_unused_stamp(stamp_id, "bought")
                typer.echo(f"Postage stamp purchased (ID: {stamp_id})")

        except exceptions.PoolNotEnabledError:
            _json_error("configuration_error", "Stamp pool is not enabled on this gateway.")
            typer.secho("ERROR: Stamp pool is not enabled on this gateway.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        except exceptions.PaymentRequiredError as e:
            _report_payment_required(e)
        except exceptions.PaymentOutcomeUnknownError as e:
            _report_payment_outcome(e, "getting the stamp", check=_wallet_stamps_command(e),
                                    missing="batch ID", check_note=_PURCHASE_TIMING_NOTE)
        except typer.Exit:
            raise  # already reported, e.g. an invalid auto-pay limit (#152)
        except Exception as e:
            refusal = _allowance_refusal(e)
            _json_error("upload_failed", f"Failed acquiring stamp: {_gw_err(redact_urls(_gw_str(e)))}", step="stamp",
                        **(refusal or {}))
            typer.secho(f"ERROR: Failed acquiring stamp: {_gw_err(redact_urls(_gw_str(e)))}", fg=typer.colors.RED, err=True)
            if refusal:
                _print_allowance_alternatives(refusal)
            raise typer.Exit(code=1)

        if owner_proof:
            # Before the stamp check: without a usable key, nothing is sent (#202)
            _check_owner_proof_key_or_exit(gw_client)

        # Wait until the stamp is usable: the gateway cannot upload to it before that
        _wait_for_stamp_usable(stamp_id, lambda: _gateway_stamp_info(gw_client, stamp_id, verbose),
                               stamp_source, stamp_check_retries, stamp_check_interval, verbose)

        # Upload manifest
        proof = _sign_owner_proof_or_exit(gw_client, stamp_id) if owner_proof else None
        typer.echo("Uploading collection to Swarm...")
        not_returned = None  # with --json: the upload worked but its result cannot be returned
        try:
            result = gw_client.upload_manifest(
                tar_path=str(tar_path),
                stamp_id=stamp_id,
                deferred=deferred,
                include_timing=verbose,
                redundancy=redundancy,
                verbose=verbose,
                owner_proof=proof,
            )
        except exceptions.PaymentRequiredError as e:
            if proof is not None:
                _report_owner_proof_payment_required(e)
            _report_payment_required(e)
        except exceptions.PaymentOutcomeUnknownError as e:
            if output_json and isinstance(e, exceptions.PaymentDeliveredNotStoredError):
                not_returned = e
            else:
                _report_payment_outcome(e, "the collection upload", final_step=True,
                                        missing="Swarm reference")
        except Exception as e:
            _report_owner_access_error(e, proof)
            _json_error("upload_failed", f"Failed uploading collection: {_gw_err(redact_urls(_gw_str(e)))}", step="upload",
                        **_gateway_error_fields(e))
            typer.secho(f"ERROR: Failed uploading collection: {_gw_err(redact_urls(_gw_str(e)))}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
    finally:
        # Remove the temp folder with the TAR on every exit
        if tmp_dir:
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)

    _unused_stamp.update(id=None, how=None)  # used: nothing to reuse

    # Output
    if output_json:
        from .models import CollectionFileInfo, CollectionProvenanceMetadata
        metadata_fields = dict(
            collection_hash=collection_hash,
            files=[CollectionFileInfo(**fi) for fi in file_infos],
            total_size=total_size,
            file_count=len(file_infos),
            stamp_id=stamp_id,
            provenance_standard=provenance_standard,
        )
        if not_returned is not None:
            # Still a JSON document for scripts (#153): the same fields with no reference
            # (model_construct, because the model requires one), plus what identifies the payment
            document = CollectionProvenanceMetadata.model_construct(
                **metadata_fields, swarm_reference=None).model_dump(mode="json")
            document.update(status="delivered_not_stored", transaction=not_returned.transaction,
                            payer=not_returned.payer, idempotency_key=not_returned.idempotency_key)
            _echo_json(json.dumps(document, indent=2))
            _report_delivered_not_stored(not_returned, "the collection upload", final_step=True)
        metadata = CollectionProvenanceMetadata(**metadata_fields, swarm_reference=result.reference)
        _echo_json(metadata.model_dump_json(indent=2))
    else:
        typer.secho(f"\nSUCCESS! Collection uploaded.", fg=typer.colors.GREEN, bold=True)
        typer.echo("Swarm Manifest Reference:")
        typer.secho(f"{result.reference}", fg=typer.colors.CYAN)
        typer.echo(f"\nFiles ({len(file_infos)}):")
        for fi in file_infos:
            typer.echo(f"  {fi['path']} ({fi['size']} bytes)")
        typer.echo(f"\nTotal size: {total_size} bytes")
        _echo_x402_spent()
        typer.echo(f"Collection hash: {collection_hash}")
        if provenance_standard:
            typer.echo(f"Provenance standard: {provenance_standard}")
        typer.echo(f"\nAccess files at:")
        bzz_base = f"bzz/{result.reference}"
        for fi in file_infos:
            typer.echo(f"  {bzz_base}/{fi['path']}")


# --- Stamps Subcommands ---

def _format_utilization(percent: Optional[float]) -> str:
    """The gateway's `utilizationPercent` for display (#143).

    Not `utilization`: that is the raw bucket fill level, so a depth-17
    batch at 50 % has utilization 1.
    """
    return "unknown" if percent is None else f"{round(percent, 1):g}%"


def _or_unknown(value) -> str:
    """A gateway value for display; the gateway sends null when it cannot tell (#143)."""
    return "unknown" if value is None else str(value)


def _format_usable(usable: Optional[bool], width: int = 0) -> str:
    """Yes, No or Unknown, padded before styling so colour codes do not count."""
    if usable is None:
        return typer.style(f"{'Unknown':<{width}}", fg=typer.colors.YELLOW)
    if usable:
        return typer.style(f"{'Yes':<{width}}", fg=typer.colors.GREEN)
    return typer.style(f"{'No':<{width}}", fg=typer.colors.RED)


# The gateway's UTC timestamp (2026-09-25T10:00:00Z), also with +00:00 and up to
# microseconds. An explicit pattern, because datetime.fromisoformat accepts
# more forms on Python 3.11+ than on 3.9 (#217).
_GATEWAY_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|\+00:00)")


def _is_iso_timestamp(value: Optional[str]) -> bool:
    """True for a UTC date and time in the gateway's form, such as 2026-12-01T10:00:00Z (#217)."""
    if not isinstance(value, str) or not _GATEWAY_TIMESTAMP.fullmatch(value):
        return False
    from datetime import datetime
    try:
        datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")  # a real date and time
    except ValueError:
        return False
    return True


def _sanitize_label(label: Optional[str]) -> str:
    """A stamp label as printable text (labels come from the gateway)."""
    return "".join(ch for ch in (label or "") if ch.isprintable())


def _format_ttl(seconds: int) -> str:
    """Format TTL seconds into human readable string."""
    if seconds < 60:
        return f"{seconds}s"
    elif seconds < 3600:
        return f"{seconds // 60}m {seconds % 60}s"
    elif seconds < 86400:
        hours = seconds // 3600
        mins = (seconds % 3600) // 60
        return f"{hours}h {mins}m"
    else:
        days = seconds // 86400
        hours = (seconds % 86400) // 3600
        return f"{days}d {hours}h"


@stamps_app.command("list")
def stamps_list(
    full: Annotated[bool, typer.Option("--full", help="Show full stamp IDs (for --stamp-id) and labels.")] = False,
    wallet: Annotated[Optional[str], typer.Option("--wallet", help="Only stamps bought by this wallet address, e.g. your x402 payer (needs x402 enabled on the gateway).")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    List all postage stamp batches. (Gateway only)

    Use --full to show complete IDs that can be passed to --stamp-id.
    """
    if _backend_config["backend"] != "gateway":
        typer.secho("ERROR: 'stamps list' requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]
    if verbose:
        typer.echo(f"Listing stamps from {_gw_url(gateway_url)}...")

    try:
        gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
        result = gw_client.list_stamps(wallet=wallet, verbose=verbose)

        if not result.stamps:
            typer.echo("No stamps found.")
            return

        # Print header
        id_width = 64 if full else 20
        header = f"\n{'ID':<{id_width}} {'Usable':<8} {'TTL':<12} {'Depth':<6} {'Utilization':<12}"
        typer.echo(header + (" Label" if full else ""))
        typer.echo("-" * (len(header) - 1 + (6 if full else 0)))

        from .core.file_utils import is_stamp_id
        for stamp in result.stamps:
            # Gateway-sent: printed only when it is a stamp ID, so it cannot carry terminal controls
            if not is_stamp_id(stamp.batchID):
                stamp_id_str = "(not a stamp ID)"
            else:
                stamp_id_str = stamp.batchID if full else f"{stamp.batchID[:8]}...{stamp.batchID[-8:]}"
            # Pad before styling: colour codes would count towards the width
            usable_str = _format_usable(stamp.usable, 8)
            ttl_str = _format_ttl(stamp.batchTTL)
            util_str = _format_utilization(stamp.utilizationPercent)
            line = f"{stamp_id_str:<{id_width}} {usable_str} {ttl_str:<12} {stamp.depth:<6} {util_str:<12}"
            if full:
                line += f" {_sanitize_label(stamp.label)}"
            typer.echo(line)

        if not full:
            typer.echo("\n(IDs shortened; use --full for complete IDs to pass to --stamp-id)")

        typer.echo(f"\nTotal: {result.total_count} stamp(s)")

    except Exception as e:
        typer.secho(f"ERROR: Failed to list stamps: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@stamps_app.command("info")
def stamps_info(
    stamp_id: Annotated[str, typer.Argument(help="Stamp batch ID to get info for.")],
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Get detailed information about a specific stamp.
    """
    stamp_id = _validated_stamp_id(stamp_id, "STAMP_ID")
    use_gateway = _backend_config["backend"] == "gateway"
    gateway_url = _backend_config["gateway_url"]
    bee_url = _backend_config["bee_url"]

    # Show warning for local backend
    if not use_gateway:
        _show_local_backend_warning()

    if verbose:
        backend_url = gateway_url if use_gateway else bee_url
        typer.echo(f"Getting stamp info from {_gw_url(backend_url)}...")

    try:
        if use_gateway:
            gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
            stamp = gw_client.get_stamp(stamp_id, verbose=verbose)
            if not stamp:
                typer.secho(f"Stamp {stamp_id} not found.", fg=typer.colors.YELLOW)
                raise typer.Exit(code=1)

            typer.echo(f"\nStamp Details:")
            typer.echo(f"  Batch ID:    {stamp_id}")  # the validated ID asked for, not the gateway's text
            typer.echo(f"  Usable:      {_format_usable(stamp.usable)}")
            # `local`: the batch is on this gateway's node. The gateway sends no `exists`.
            typer.echo(f"  Local:       {'Unknown' if stamp.local is None else 'Yes' if stamp.local else 'No'}")
            typer.echo(f"  TTL:         {_format_ttl(stamp.batchTTL)}")
            typer.echo(f"  Depth:       {stamp.depth}")
            typer.echo(f"  Amount:      {_sanitize_gateway_text(stamp.amount) or 'N/A'}")
            typer.echo(f"  Utilization: {_format_utilization(stamp.utilizationPercent)}")
            if stamp.label:
                typer.echo(f"  Label:       {_sanitize_label(stamp.label)}")
        else:
            stamp_info = swarm_client.get_stamp_info(bee_url, stamp_id, verbose=verbose)
            if not stamp_info:
                typer.secho(f"Stamp {stamp_id} not found.", fg=typer.colors.YELLOW)
                raise typer.Exit(code=1)

            typer.echo(f"\nStamp Details:")
            typer.echo(f"  Batch ID:    {stamp_id}")
            typer.echo(f"  Usable:      {'Yes' if stamp_info.get('usable') else 'No'}")
            typer.echo(f"  Exists:      {'Yes' if stamp_info.get('exists') else 'No'}")
            ttl = stamp_info.get('batchTTL')
            typer.echo(f"  TTL:         {_format_ttl(ttl) if ttl else 'N/A'}")
            # Bee-sent values: cleaned of control characters before printing
            typer.echo(f"  Depth:       {_sanitize_gateway_text(str(stamp_info.get('depth', 'N/A'))) or 'N/A'}")
            typer.echo(f"  Amount:      {_sanitize_gateway_text(str(stamp_info.get('amount', 'N/A'))) or 'N/A'}")

    except typer.Exit:
        raise
    except Exception as e:
        typer.secho(f"ERROR: Failed to get stamp info: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


def _extend_ownership_hint(gateway_message: Optional[str]) -> None:
    """What to do about a 403 STAMP_OWNERSHIP_DENIED to stamps extend, on stderr (#254).

    The reason is one of swarm_connect's check_access refusals, checked
    before any payment: only "stamp owned by ..." can be solved by a paid
    rerun from the owning wallet; a pool stamp or one registered to no
    owner is refused the same way when paid. Other text gets no hint.
    """
    reason = (gateway_message or "").lower()
    if "gateway pool" in reason:
        typer.echo("This stamp is in the gateway's pool and belongs to no one yet, so it cannot be "
                   "extended directly. Take a stamp from the pool with upload --usePool: it is then "
                   "handed to you.", err=True)
    elif "not registered" in reason:
        typer.echo("No wallet owns this stamp on this gateway, for example because it was bought "
                   "outside this gateway or the gateway's ownership records were reset, so this "
                   "gateway cannot extend it.", err=True)
    elif "stamp owned by" in reason and _backend_config["free_tier"]:
        # --free sends X-Payment-Mode: free, which the gateway serves as unpaid
        typer.echo("A stamp you bought can be extended only with a paid request from the same "
                   "wallet.", err=True)
        if _x402_config["enabled"]:
            # With --x402 already on, dropping --free is all it takes
            typer.echo("Run it again without --free.", err=True)
        else:
            # Without --free alone, the gateway's 402 would point back to --free.
            # --x402 only with the real-money warning; no offer to read here.
            typer.echo("Run it again with --x402 instead of --free.", err=True)
            typer.echo(paying_instead_warning(False), err=True)


@stamps_app.command("extend")
def stamps_extend(
    stamp_id: Annotated[str, typer.Argument(help="Stamp batch ID to extend.")],
    duration_hours: Annotated[Optional[int], typer.Option(
        "--duration-hours", "--duration", "-d",
        help="Hours to add to the stamp (min 24). Default: the gateway's default, 25 hours.")] = None,
    amount: Annotated[Optional[int], typer.Option(
        "--amount", "-a",
        help="Legacy: PLUR per chunk to add, instead of --duration-hours. "
             "The gateway refuses an amount worth less than 24 hours.")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Extend an existing stamp. (Gateway only)

    The gateway charges for an extension like a purchase. A stamp you bought
    can be extended only with a paid request from the same wallet (--x402);
    the free tier (--free) can extend only shared stamps.
    """
    stamp_id = _validated_stamp_id(stamp_id, "STAMP_ID")
    if _backend_config["backend"] != "gateway":
        typer.secho("ERROR: 'stamps extend' requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    if amount is not None and duration_hours is not None:
        typer.secho("ERROR: Give --duration-hours or --amount, not both.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    if amount is not None and amount <= 0:
        typer.secho(f"ERROR: --amount must be greater than 0, got {amount}.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    if duration_hours is not None and duration_hours < 24:
        typer.secho(f"ERROR: --duration-hours must be at least 24, got {duration_hours}.",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]
    if verbose:
        if amount is not None:
            what = f"amount {amount} PLUR per chunk"
        else:
            what = f"{duration_hours or 'the default'} hours"
        typer.echo(f"Extending stamp {stamp_id} by {what}...")

    try:
        gw_client = _get_gateway_client_with_x402(gateway_url, verbose)
        result = gw_client.extend_stamp_details(stamp_id, amount=amount, duration_hours=duration_hours,
                                                verbose=verbose)
        typer.secho(f"SUCCESS: Stamp extended.", fg=typer.colors.GREEN)
        # The operator's own validated stamp ID, never the gateway's text
        typer.echo(f"Batch ID: {stamp_id}")
        # The gateway reads the expiry right after the top-up, so it may not
        # include this extension yet
        if _is_iso_timestamp(result.expires_at):
            typer.echo(f"Expiry reported by the gateway: {result.expires_at} (an estimate at today's "
                       "price, read right after the top-up; it may not include this extension yet. "
                       f"Check with: swarm-prov-upload stamps info {stamp_id})")
        else:
            typer.echo("Expiry: not available. Check with: "
                       f"swarm-prov-upload stamps info {stamp_id}")
    except exceptions.PaymentRequiredError as e:
        _report_payment_required(e)
    except exceptions.PaymentOutcomeUnknownError as e:
        _report_payment_outcome(
            e, "the stamp extension", final_step=True,
            final_note="The batch ID is the stamp ID you gave. Do not pay again.",
            final_stdout=["SUCCESS: Stamp extended.", f"Batch ID: {stamp_id}"],
            check=f"swarm-prov-upload stamps info {stamp_id}",
            # The CLI knows the amount added only when --amount was given
            check_note=("The extension worked if the Amount it shows is higher"
                        + (f" by {amount}" if amount is not None else "")
                        + " and the TTL is longer than before the extension. The new values "
                        "may take a few minutes to show."),
        )
    except typer.Exit:
        raise  # already reported, e.g. an invalid auto-pay limit (#152)
    except Exception as e:
        cause = e.__cause__
        # extend_stamp's ConnectionError text starts with "Failed to extend
        # stamp <id>:"; print its cause so the prefix appears once.
        detail = cause if isinstance(e, ConnectionError) and cause is not None else e
        typer.secho(f"ERROR: Failed to extend stamp: {_gw_err(detail)}", fg=typer.colors.RED, err=True)
        if isinstance(cause, exceptions.GatewayHTTPError) and cause.code == "STAMP_OWNERSHIP_DENIED":
            _extend_ownership_hint(cause.gateway_message)
        raise typer.Exit(code=1)


@stamps_app.command("pool-status")
def stamps_pool_status(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Show stamp pool status and availability. (Gateway only)
    """
    if _backend_config["backend"] != "gateway":
        typer.secho("ERROR: 'stamps pool-status' requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]
    if verbose:
        typer.echo(f"Getting pool status from {_gw_url(gateway_url)}...")

    try:
        gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
        status = gw_client.get_pool_status(verbose=verbose)

        typer.echo(f"\nStamp Pool Status:")
        typer.echo("-" * 50)

        # Enabled status
        enabled_str = typer.style("Enabled", fg=typer.colors.GREEN) if status.enabled else typer.style("Disabled", fg=typer.colors.RED)
        typer.echo(f"  Status:       {enabled_str}")

        if not status.enabled:
            typer.echo("\nPool is not enabled on this gateway.")
            return

        # Total stamps
        typer.echo(f"  Total stamps: {status.total_stamps}")

        # Low reserve warning
        if status.low_reserve_warning:
            typer.secho(f"  Warning:      Pool is below target reserve levels", fg=typer.colors.YELLOW)

        # Available stamps by depth/size
        typer.echo(f"\n  Availability by size:")
        size_names = {"17": "small", "20": "medium", "22": "large"}
        for depth_str, count in status.current_levels.items():
            # Gateway-sent text below is cleaned of control characters before printing
            size_name = size_names.get(depth_str, f"depth-{_sanitize_gateway_text(str(depth_str), limit=10) or ''}")
            target = status.reserve_config.get(depth_str, 0)
            available = len(status.available_stamps.get(depth_str, []))
            status_color = typer.colors.GREEN if available > 0 else typer.colors.RED
            typer.echo(f"    {size_name:<8} (depth {_sanitize_gateway_text(str(depth_str), limit=10) or ''}): {typer.style(str(available), fg=status_color)} available / {count} total (target: {target})")

        # Maintenance info
        if status.last_check:
            typer.echo(f"\n  Last check:   {_sanitize_gateway_text(status.last_check) or ''}")
        if status.next_check:
            typer.echo(f"  Next check:   {_sanitize_gateway_text(status.next_check) or ''}")

        # Errors
        if status.errors:
            typer.echo(f"\n  Errors:")
            for error in status.errors:
                typer.secho(f"    - {_gw_clean(str(error), limit=500) or ''}", fg=typer.colors.RED)

    except exceptions.PoolNotEnabledError:
        typer.secho("Pool is not enabled on this gateway.", fg=typer.colors.YELLOW)
    except Exception as e:
        typer.secho(f"ERROR: Failed to get pool status: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@stamps_app.command("check")
def stamps_check(
    stamp_id: Annotated[str, typer.Argument(help="Stamp batch ID to check.")],
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Check if a stamp can be used for uploads. (Gateway only)

    Returns detailed health check including errors and warnings.
    """
    stamp_id = _validated_stamp_id(stamp_id, "STAMP_ID")
    if _backend_config["backend"] != "gateway":
        typer.secho("ERROR: 'stamps check' requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]
    if verbose:
        typer.echo(f"Checking stamp health from {_gw_url(gateway_url)}...")

    try:
        gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
        health = gw_client.check_stamp_health(stamp_id, verbose=verbose)

        typer.echo(f"\nStamp Health Check:")
        typer.echo("-" * 50)
        # The validated ID asked for, not the gateway's text; other gateway text is cleaned
        typer.echo(f"  Stamp ID:   {stamp_id[:16]}...{stamp_id[-8:]}")

        # Can upload status
        if health.can_upload:
            typer.secho(f"  Can upload: Yes", fg=typer.colors.GREEN)
        else:
            typer.secho(f"  Can upload: No", fg=typer.colors.RED)

        # Errors (blocking issues)
        if health.errors:
            typer.echo(f"\n  Errors (blocking):")
            for issue in health.errors:
                typer.secho(f"    [{_gw_clean(issue.code) or ''}] "
                            f"{_gw_clean(issue.message, limit=500) or ''}", fg=typer.colors.RED)
                if issue.suggestion:
                    typer.echo(f"      Suggestion: {_gw_clean(issue.suggestion, limit=500) or ''}")
                if issue.details and verbose:
                    for key, value in issue.details.items():
                        typer.echo(f"      {_sanitize_gateway_text(str(key)) or ''}: "
                                   f"{_sanitize_gateway_text(str(value), limit=200) or ''}")

        # Warnings (non-blocking)
        if health.warnings:
            typer.echo(f"\n  Warnings:")
            for issue in health.warnings:
                typer.secho(f"    [{_gw_clean(issue.code) or ''}] "
                            f"{_gw_clean(issue.message, limit=500) or ''}", fg=typer.colors.YELLOW)
                if issue.suggestion:
                    typer.echo(f"      Suggestion: {_gw_clean(issue.suggestion, limit=500) or ''}")
                if issue.details and verbose:
                    for key, value in issue.details.items():
                        typer.echo(f"      {_sanitize_gateway_text(str(key)) or ''}: "
                                   f"{_sanitize_gateway_text(str(value), limit=200) or ''}")

        # Detailed status (verbose only)
        if health.status and verbose:
            typer.echo(f"\n  Detailed status:")
            for key, value in health.status.items():
                typer.echo(f"    {_sanitize_gateway_text(str(key)) or ''}: {_sanitize_gateway_text(str(value), limit=200) or ''}")

        # Exit with error code if can't upload
        if not health.can_upload:
            raise typer.Exit(code=1)

    except typer.Exit:
        raise
    except Exception as e:
        typer.secho(f"ERROR: Failed to check stamp health: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


# --- Info Commands ---

@app.command()
def wallet(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Show wallet address and BZZ balance. (Gateway only)
    """
    if _backend_config["backend"] != "gateway":
        typer.secho("ERROR: 'wallet' requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]
    if verbose:
        typer.echo(f"Getting wallet info from {_gw_url(gateway_url)}...")

    try:
        gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
        wallet_info = gw_client.get_wallet(verbose=verbose)
        typer.echo(f"\nWallet Information:")
        typer.echo(f"  Address: {wallet_info.walletAddress}")
        typer.echo(f"  BZZ Balance: {_or_unknown(wallet_info.bzzBalance)}")
    except Exception as e:
        typer.secho(f"ERROR: Failed to get wallet info: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@app.command()
def chequebook(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Show chequebook address and balance. (Gateway only)
    """
    if _backend_config["backend"] != "gateway":
        typer.secho("ERROR: 'chequebook' requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]
    if verbose:
        typer.echo(f"Getting chequebook info from {_gw_url(gateway_url)}...")

    try:
        gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
        cheque_info = gw_client.get_chequebook(verbose=verbose)
        typer.echo(f"\nChequebook Information:")
        typer.echo(f"  Address:           {cheque_info.chequebookAddress}")
        typer.echo(f"  Available Balance: {_or_unknown(cheque_info.availableBalance)}")
        typer.echo(f"  Total Balance:     {_or_unknown(cheque_info.totalBalance)}")
    except Exception as e:
        typer.secho(f"ERROR: Failed to get chequebook info: {_gw_err(e)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@app.command()
def health(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Check if the backend is healthy and reachable.
    """
    import time as time_module

    use_gateway = _backend_config["backend"] == "gateway"
    gateway_url = _backend_config["gateway_url"]
    bee_url = _backend_config["bee_url"]
    backend_url = gateway_url if use_gateway else bee_url

    # Show warning for local backend
    if not use_gateway:
        _show_local_backend_warning()

    if verbose:
        typer.echo(f"Checking health of {_gw_url(backend_url)}...")

    start_time = time_module.time()
    try:
        if use_gateway:
            gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
            is_healthy = gw_client.health_check(verbose=verbose)
        else:
            # For local Bee, try to get stamps endpoint as health check
            import requests
            response = requests.get(f"{bee_url}/health", timeout=10)
            is_healthy = response.status_code == 200

        elapsed_ms = int((time_module.time() - start_time) * 1000)

        if is_healthy:
            typer.secho(f"✓ Backend: {_gw_url(backend_url)}", fg=typer.colors.GREEN)
            typer.secho(f"✓ Status: Healthy", fg=typer.colors.GREEN)
            typer.echo(f"  Response time: {elapsed_ms}ms")
        else:
            typer.secho(f"✗ Backend: {_gw_url(backend_url)}", fg=typer.colors.RED)
            typer.secho(f"✗ Status: Unhealthy", fg=typer.colors.RED)
            raise typer.Exit(code=1)

    except typer.Exit:
        raise
    except Exception as e:
        typer.secho(f"✗ Backend: {_gw_url(backend_url)}", fg=typer.colors.RED)
        typer.secho(f"✗ Status: Unreachable", fg=typer.colors.RED)
        if verbose:
            typer.echo(f"  Error: {_gw_err(e)}")
        raise typer.Exit(code=1)


# --- x402 Subcommands ---

@x402_app.command("status")
def x402_status(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Show x402 payment configuration status.
    """
    import os

    typer.echo("\nx402 Payment Configuration:")
    typer.echo("-" * 40)

    # Enabled status
    enabled = _x402_config["enabled"]
    enabled_str = typer.style("Enabled", fg=typer.colors.GREEN) if enabled else typer.style("Disabled", fg=typer.colors.YELLOW)
    typer.echo(f"  Status:       {enabled_str}")

    # Network, and what chose it (#257)
    network, source = _x402_network()
    network_color = typer.colors.CYAN if network == "base-sepolia" else typer.colors.MAGENTA
    origin = (f"from {source}" if source else
              f"default for the gateway {redact_url(_backend_config['gateway_url'])}")
    typer.echo(f"  Network:      {typer.style(network, fg=network_color)} ({origin})")
    if network == "base":
        typer.secho("  Note: base is Base mainnet; payments use real USDC on Base mainnet.",
                    fg=typer.colors.YELLOW)

    # Auto-pay settings
    auto_pay = _x402_config["auto_pay"]
    max_pay = _auto_pay_limit()
    auto_str = typer.style("Yes", fg=typer.colors.GREEN) if auto_pay else typer.style("No", fg=typer.colors.YELLOW)
    typer.echo(f"  Auto-pay:     {auto_str}")
    if max_pay is None:
        typer.echo(f"  Max auto-pay: {_x402_config['max_auto_pay_usd']!r}")
        typer.secho("  WARNING: X402_MAX_AUTO_PAY_USD is not a finite number of 0 or more; "
                    "commands that pay will exit with an error.", fg=typer.colors.YELLOW)
    else:
        typer.echo(f"  Max auto-pay: ${_format_max_pay(max_pay)}")
    if auto_pay and network == "base" and max_pay is not None and not _auto_pay_cap_set():
        typer.secho("  WARNING: auto-pay is refused on Base mainnet until you set --max-pay or "
                    "X402_MAX_AUTO_PAY_USD (above 0); the built-in limit does not count.",
                    fg=typer.colors.YELLOW)
    expected_pay_to = _x402_config.get("expected_pay_to")
    typer.echo(f"  Pay-to pin:   {expected_pay_to or 'none (any recipient the gateway names)'}")
    if expected_pay_to and not re.fullmatch(r"0x[0-9a-fA-F]{40}", expected_pay_to.strip()):
        typer.secho("  WARNING: X402_EXPECTED_PAY_TO is not an address; every payment will be refused.",
                    fg=typer.colors.RED)

    # Check for private key the way the signer does (#141); show only the
    # name of the variable it came from, never the key
    from .core.x402_client import (INVALID_PRIVATE_KEY_ENV_MESSAGE, printable_key_env_name,
                                   resolve_x402_private_key, x402_private_key_env_name)
    pk_env_name = x402_private_key_env_name()  # None when invalid: never print the raw value
    pk_source = resolve_x402_private_key()[1]
    has_pk = pk_source is not None
    pk_str = (typer.style("Configured", fg=typer.colors.GREEN)
              + f" (from {printable_key_env_name(pk_source)})" if has_pk
              else typer.style("Not set", fg=typer.colors.RED))
    typer.echo(f"  Private key:  {pk_str}")
    if pk_env_name is None:
        typer.secho(f"  WARNING: {INVALID_PRIVATE_KEY_ENV_MESSAGE}; no key is read.", fg=typer.colors.RED)

    # x402 version: the setting, and what the gateway accepts (#249)
    from .core.x402_client import INVALID_PROTOCOL_MESSAGE, parse_protocol
    protocol = parse_protocol(_x402_config.get("protocol"))
    if protocol is None:
        typer.echo("  Protocol:     invalid")
        typer.secho(f"  WARNING: X402_PROTOCOL is invalid ({INVALID_PROTOCOL_MESSAGE}); "
                    "commands that pay will exit with an error.", fg=typer.colors.YELLOW)
    else:
        explained = {"auto": "x402 v2 when the gateway offers it, else v1",
                     "v1": "x402 v1 only (X-PAYMENT)", "v2": "x402 v2 only (PAYMENT-SIGNATURE)"}
        typer.echo(f"  Protocol:     {protocol} ({explained[protocol]})")
    if _backend_config["backend"] == "gateway":
        versions = _gateway_x402_versions(_backend_config["gateway_url"], verbose)
        if versions is None:
            offered = "unknown (the gateway's health check could not be read)"
        elif not versions:
            offered = "none (x402 is not enabled on this gateway)"
        else:
            offered = ", ".join(f"v{v}" for v in versions)
        typer.echo(f"  Gateway offers: {offered} ({redact_url(_backend_config['gateway_url'])})")

    if has_pk and verbose:
        # Show wallet address (safe to display)
        try:
            from .core.x402_client import X402Client
            client = X402Client(network=network)
            typer.echo(f"  Wallet:       {client.wallet_address}")
        except Exception as e:
            typer.echo(f"  Wallet:       {typer.style(f'Error: {redact_urls(str(e))}', fg=typer.colors.RED)}")

    typer.echo("")

    if not has_pk:
        if pk_env_name is None:
            typer.echo("To enable x402 payments, set X402_PRIVATE_KEY_ENV to a variable name")
            typer.echo("(or unset it to use X402_PRIVATE_KEY), and put your key in that variable.")
        elif printable_key_env_name(pk_env_name) == pk_env_name:
            typer.echo("To enable x402 payments, set your private key for one command,")
            typer.echo("reading it from your password manager (not typed into the shell):")
            typer.echo(f"  {pk_env_name}=\"$(op read 'op://<vault>/<item>/<field>')\" swarm-prov-upload x402 status")
            typer.echo("Or keep it in a .env file with mode 600 (chmod 600 .env), never committed.")
        else:
            typer.echo(f"To enable x402 payments, put your private key in {printable_key_env_name(pk_env_name)},")
            typer.echo("reading it from your password manager (not typed into the shell),")
            typer.echo("or keep it in a .env file with mode 600 (chmod 600 .env), never committed.")
        typer.echo("")


@x402_app.command("balance")
def x402_balance(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Show USDC balance for the x402 wallet.
    """
    import os

    # Check for private key, the same way the signer does (#141)
    from .core.x402_client import (INVALID_PRIVATE_KEY_ENV_MESSAGE, printable_key_env_name,
                                   resolve_x402_private_key, x402_private_key_env_name)
    pk_env_name = x402_private_key_env_name()  # None when invalid: never print the raw value
    has_pk = resolve_x402_private_key()[0] is not None

    if pk_env_name is None:
        typer.secho(f"ERROR: {INVALID_PRIVATE_KEY_ENV_MESSAGE}.", fg=typer.colors.RED, err=True)
        typer.echo("Set it to the name of the variable that holds your key, or unset it.")
        raise typer.Exit(code=1)
    if not has_pk:
        typer.secho(f"ERROR: No private key configured.", fg=typer.colors.RED, err=True)
        if printable_key_env_name(pk_env_name) == pk_env_name:
            typer.echo("Set your private key for one command, reading it from your password manager:")
            typer.echo(f"  {pk_env_name}=\"$(op read 'op://<vault>/<item>/<field>')\" swarm-prov-upload x402 balance")
        else:
            typer.echo(f"Set your private key in {printable_key_env_name(pk_env_name)}, "
                       "reading it from your password manager.")
        typer.echo("Or keep it in a .env file with mode 600 (chmod 600 .env), never committed.")
        raise typer.Exit(code=1)

    network = _x402_network()[0]

    try:
        from .core.x402_client import X402Client
        client = X402Client(network=network)

        if verbose:
            typer.echo(f"Checking balance on {network}...")

        raw_balance, usdc_balance = client.get_usdc_balance()

        typer.echo(f"\nx402 Wallet Balance:")
        typer.echo("-" * 40)
        typer.echo(f"  Network: {network}")
        typer.echo(f"  Address: {client.wallet_address}")
        typer.echo(f"  USDC:    {typer.style(f'${usdc_balance:.6f}', fg=typer.colors.GREEN, bold=True)}")

        if network == "base-sepolia":
            typer.echo("")
            typer.echo("Get testnet USDC: https://faucet.circle.com/")
            typer.echo(f"(test USDC works only on the staging gateway: {config.GATEWAY_STAGING_URL})")

    except Exception as e:
        typer.secho(f"ERROR: Failed to get balance: {redact_urls(str(e))}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@x402_app.command("info")
def x402_info():
    """
    Show x402 setup instructions and useful links.
    """
    typer.echo("\nx402 Payment Setup Guide")
    typer.echo("=" * 50)

    typer.echo("\n1. Get a wallet private key:")
    typer.echo("   - Create new: Use MetaMask or any Ethereum wallet")
    typer.echo("   - Export private key (starts with 0x)")

    typer.echo("\n2. Set X402_PRIVATE_KEY for one command, without typing the key")
    typer.echo("   (it would stay in your shell history). Read it from your password")
    typer.echo("   manager's CLI (1Password op, pass, macOS security), for example:")
    typer.echo("   X402_PRIVATE_KEY=\"$(op read 'op://<vault>/<item>/<field>')\" \\")
    typer.echo(f"     swarm-prov-upload --gateway-url {config.GATEWAY_STAGING_URL} --x402 upload --file data.txt")
    typer.echo("   (this example uses the staging gateway, test USDC; see step 3)")
    typer.echo("   If you keep it in a .env file instead: chmod 600 .env, never commit it.")
    typer.echo("   (X402_PRIVATE_KEY_ENV can name another variable; the legacy")
    typer.echo("   SWARM_X402_PRIVATE_KEY is still read. See docs/x402-setup.md.)")

    typer.echo("\n3. Fund the wallet with USDC (no ETH needed: the facilitator pays gas).")
    typer.echo(f"   The default gateway ({config.GATEWAY_DEFAULT_URL}) charges")
    typer.echo("   real USDC on Base mainnet. The network follows the gateway: base (real USDC)")
    typer.echo("   on the default gateway, base-sepolia on the staging gateway. X402_NETWORK or")
    typer.echo("   --x402-network sets it for any other gateway.")
    typer.echo("   Test USDC on Base Sepolia (https://faucet.circle.com/) works only with the staging gateway:")
    typer.echo(f"   --gateway-url {config.GATEWAY_STAGING_URL}")
    typer.echo("   Or try the rate-limited free tier first, without a wallet: --free")

    typer.echo("\n4. Enable x402 when uploading (asks before each payment unless auto-pay is on).")
    typer.echo("   On the staging gateway:")
    typer.echo(f"   swarm-prov-upload --gateway-url {config.GATEWAY_STAGING_URL} --x402 upload --file data.txt")
    typer.echo("   On the default gateway (real USDC):")
    typer.echo("   swarm-prov-upload --x402 upload --file data.txt")

    typer.echo("\n5. Without auto-pay (--auto-pay or X402_AUTO_PAY=true), the CLI asks before each")
    typer.echo("   payment: check the amount in the prompt before you confirm.")
    typer.echo("   --max-pay (X402_MAX_AUTO_PAY_USD) is the per-payment limit for auto-pay only.")
    typer.echo("   If you enable auto-pay, keep it small. This software is alpha; spend small amounts.")
    typer.echo("   On the default gateway, auto-pay needs --max-pay (or X402_MAX_AUTO_PAY_USD) above 0:")
    typer.echo("   swarm-prov-upload --x402 --auto-pay --max-pay 0.05 upload --file data.txt")

    typer.echo("\nConfiguration options (.env or environment):")
    typer.echo("   X402_ENABLED=true          # Enable by default")
    typer.echo("   X402_NETWORK=base          # unset: follows the gateway (base for the default")
    typer.echo("                              # gateway, real USDC; base-sepolia for others)")
    typer.echo("   X402_AUTO_PAY=false        # Auto-pay without prompts")
    typer.echo("   X402_MAX_AUTO_PAY_USD=1.00 # Max auto-pay per payment")

    typer.echo("\nUseful commands:")
    typer.echo("   swarm-prov-upload x402 status   # Check configuration")
    typer.echo("   swarm-prov-upload x402 balance  # Check USDC balance")
    typer.echo("")


# --- Notary Subcommands ---

@notary_app.command("info")
def notary_info(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Get notary service status and signer address. (Gateway only)
    """
    if _backend_config["backend"] != "gateway":
        typer.secho("ERROR: 'notary info' requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]
    if verbose:
        typer.echo(f"Getting notary info from {_gw_url(gateway_url)}...")

    try:
        gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
        info = gw_client.get_notary_info(verbose=verbose)

        typer.echo(f"\nNotary Service:")
        typer.echo("-" * 40)

        # Enabled status
        enabled_str = typer.style("Yes", fg=typer.colors.GREEN) if info.enabled else typer.style("No", fg=typer.colors.RED)
        typer.echo(f"  Enabled:   {enabled_str}")

        # Available status
        available_str = typer.style("Yes", fg=typer.colors.GREEN) if info.available else typer.style("No", fg=typer.colors.YELLOW)
        typer.echo(f"  Available: {available_str}")

        # Address
        # Gateway text: control characters removed before printing (#276)
        address = _sanitize_gateway_text(info.address)
        if address:
            typer.echo(f"  Address:   {address}")
        else:
            typer.echo(f"  Address:   {typer.style('Not configured', fg=typer.colors.YELLOW)}")

        # Message
        message = _gw_clean(info.message, limit=200)
        if message:
            typer.echo(f"  Message:   {message}")

        typer.echo("")

    except exceptions.NotaryNotEnabledError:
        typer.secho("Notary signing is not enabled on this gateway.", fg=typer.colors.YELLOW)
    except Exception as e:
        typer.secho("ERROR: Failed to get notary info: "
                    f"{_gw_clean(_gw_err(e), limit=500) or type(e).__name__}",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@notary_app.command("status")
def notary_status(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Quick health check for notary service. (Gateway only)
    """
    if _backend_config["backend"] != "gateway":
        typer.secho("ERROR: 'notary status' requires gateway backend. Use --backend gateway", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    gateway_url = _backend_config["gateway_url"]
    if verbose:
        typer.echo(f"Checking notary status from {_gw_url(gateway_url)}...")

    try:
        gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
        status = gw_client.get_notary_status(verbose=verbose)

        if status.available:
            typer.secho(f"✓ Notary service: Available", fg=typer.colors.GREEN)
            # Gateway text: cleaned before it is shortened (#276)
            address = _sanitize_gateway_text(status.address)
            if address:
                addr_short = f"{address[:10]}...{address[-4:]}"
                typer.echo(f"  Address: {addr_short}")
        else:
            typer.secho(f"✗ Notary service: Not available", fg=typer.colors.RED)
            if not status.enabled:
                typer.echo("  Reason: Not enabled on this gateway")
            else:
                typer.echo("  Reason: Enabled but not configured")
            raise typer.Exit(code=1)

    except exceptions.NotaryNotEnabledError:
        typer.secho(f"✗ Notary service: Not enabled", fg=typer.colors.RED)
        raise typer.Exit(code=1)
    except typer.Exit:
        raise
    except Exception as e:
        typer.secho("✗ Notary service: Error - "
                    f"{_gw_clean(_gw_err(e), limit=500) or type(e).__name__}",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@notary_app.command("verify")
def notary_verify(
    file: Annotated[Path, typer.Option(
        "--file", "-f",
        help="Path to the signed JSON document to verify.",
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        resolve_path=True,
    )],
    address: Annotated[Optional[str], typer.Option(
        "--address", "-a", envvar="NOTARY_ADDRESS", show_envvar=True,
        help="Expected signer address (fetched from gateway if not provided)."
    )] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False
):
    """
    Verify a notary signature on a local JSON file. (Gateway only for address lookup)
    """
    from .core.notary_utils import verify_notary_signature, extract_notary_signature

    # Read and parse the file
    try:
        content = file.read_text(encoding="utf-8")
        document = json.loads(content)
    except json.JSONDecodeError as e:
        typer.secho(f"ERROR: File is not valid JSON: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    except Exception as e:
        typer.secho(f"ERROR: Failed to read file: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    # Check if document has a notary signature
    notary_sig = extract_notary_signature(document)
    if not notary_sig:
        typer.secho("No notary signature found in document.", fg=typer.colors.YELLOW)
        raise typer.Exit(code=1)

    # Get expected address
    expected_address = address
    if not expected_address:
        if _backend_config["backend"] != "gateway":
            typer.secho("ERROR: No --address provided and gateway backend not configured.", fg=typer.colors.RED, err=True)
            typer.echo("Provide --address or use --backend gateway to fetch address from gateway.")
            raise typer.Exit(code=1)

        gateway_url = _backend_config["gateway_url"]
        if verbose:
            typer.echo(f"Fetching notary address from {_gw_url(gateway_url)}...")

        try:
            gw_client = GatewayClient(base_url=gateway_url, free_tier=_backend_config["free_tier"])
            info = gw_client.get_notary_info(verbose=verbose)
            expected_address = info.address
            if not expected_address:
                typer.secho("ERROR: Gateway notary has no address configured.", fg=typer.colors.RED, err=True)
                raise typer.Exit(code=1)
        except exceptions.NotaryNotEnabledError:
            typer.secho("ERROR: Notary not enabled on gateway. Provide --address manually.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        except typer.Exit:
            raise
        except Exception as e:
            typer.secho("ERROR: Failed to get notary address: "
                        f"{_gw_clean(_gw_err(e), limit=500) or type(e).__name__}",
                        fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

    # Display signature info
    typer.echo(f"\nSignature Verification:")
    typer.echo("-" * 50)
    # Fields of the file: control characters removed before printing, and
    # before shortening, so a cut cannot split or keep a sequence (#276)
    typer.echo(f"  Type:      {_sanitize_gateway_text(notary_sig.get('type')) or 'unknown'}")

    signer = notary_sig.get("signer", "")
    shown_signer = _sanitize_gateway_text(signer) or ""
    signer_short = (f"{shown_signer[:10]}...{shown_signer[-4:]}"
                    if len(shown_signer) > 14 else shown_signer)
    typer.echo(f"  Signer:    {signer_short}")
    typer.echo(f"  Timestamp: {_sanitize_gateway_text(notary_sig.get('timestamp')) or 'unknown'}")

    if verbose:
        typer.echo(f"  Data hash: {_sanitize_gateway_text(notary_sig.get('data_hash')) or 'unknown'}")
        sig_value = _sanitize_gateway_text(notary_sig.get("signature"), limit=500) or ""
        sig_short = f"{sig_value[:20]}...{sig_value[-8:]}" if len(sig_value) > 28 else sig_value
        typer.echo(f"  Signature: {sig_short}")
        hashed_fields = _sanitize_gateway_text(notary_sig.get("hashed_fields"), limit=200)
        if hashed_fields:
            typer.echo(f"  Hashed fields: {hashed_fields}")
        msg_format = _sanitize_gateway_text(notary_sig.get("signed_message_format"), limit=200)
        if msg_format:
            typer.echo(f"  Message format: {msg_format}")

    # Verify. A signature by the other known Datafund notary is named, with
    # how to accept it (#320)
    is_valid, error_msg = verify_notary_signature(
        document, expected_address,
        expected_label=("the notary set in --address / NOTARY_ADDRESS" if address
                        else "the notary of the gateway it was checked against"),
        accept_hint="Set --address to {address} to accept it.")

    if is_valid:
        typer.secho(f"\n  Result:    ✓ VERIFIED", fg=typer.colors.GREEN, bold=True)
        if signer.lower() == expected_address.lower():
            typer.echo(f"             Signer matches gateway notary")
    else:
        typer.secho(f"\n  Result:    ✗ FAILED", fg=typer.colors.RED, bold=True)
        # error_msg can quote the signer, a value from the file
        typer.echo(f"             {_sanitize_gateway_text(error_msg, limit=500) or ''}")
        raise typer.Exit(code=1)


# --- Chain Subcommands ---

# Help for --gas on every chain write command (#180)
_GAS_HELP = (
    "Explicit gas limit. Skips gas estimation, so a transaction that would "
    "revert is still sent and costs gas."
)


def _insufficient_funds_json(e: "exceptions.InsufficientFundsError") -> dict:
    """JSON fields for an InsufficientFundsError."""
    from .chain.provider import CHAIN_PRESETS

    data = {
        "error": "insufficient_funds",
        "message": str(e),
        "wallet_address": e.wallet_address,
        "balance_eth": f"{(e.balance_wei or 0) / 1e18:.6f}",
        "estimated_cost_eth": f"{(e.estimated_cost_wei or 0) / 1e18:.6f}",
        "chain": e.chain_name,
    }
    preset = CHAIN_PRESETS.get(e.chain_name or "", {})
    if preset.get("faucet_url"):
        data["faucet_url"] = preset["faucet_url"]
    if preset.get("bridge_url"):
        data["bridge_url"] = preset["bridge_url"]
    return data


def _rpc_rejection_message(e: Exception) -> Optional[str]:
    """The node's message if e is a JSON-RPC error answer, else None."""
    try:
        from .core.chain_client import _rpc_rejection_message as rejection_message
    except ImportError:
        return None
    return rejection_message(e)


def _print_chain_traceback(e: Exception, verbose: bool) -> None:
    """With verbose, print the traceback of a chain error to stderr, URLs redacted.

    Local variables are not printed. ChainClient redacts the exception chain
    of the chain errors it raises (#187); redact_urls also covers the rest,
    and the secret parts of the gateway URL are removed too (#275).
    """
    if not verbose:
        return
    import traceback

    trace = "".join(traceback.format_exception(type(e), e, e.__traceback__))
    # A validation error in the chain repeats the gateway's values, cut in the
    # middle: put its value-free description in its place (#275)
    seen, link = set(), e
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        shown = _gw_str(link)
        if shown != str(link) and str(link):
            trace = trace.replace(str(link), shown)
        link = link.__cause__ or link.__context__
    typer.echo(_gw_err(redact_urls(trace)), err=True)


def _report_unexpected_chain_error(e: Exception, verbose: bool = False) -> None:
    """Print an error that no chain command handles, without the RPC URL.

    Raw requests and web3 errors repeat the RPC URL, which can carry a
    provider API key. Uncaught, they reached the user in a traceback that
    also lists local variables (#169). With verbose, the traceback is
    printed without local variables and with URLs redacted.
    """
    _print_chain_traceback(e, verbose)
    rejection = _rpc_rejection_message(e)
    if rejection is not None:
        _json_error("chain_error", f"The RPC rejected the request: {redact_urls(rejection)}")
        typer.secho(f"ERROR: The RPC rejected the request: {redact_urls(rejection)}",
                    fg=typer.colors.RED, err=True)
        return
    try:
        from .core.chain_client import _is_rpc_failure
        rpc_failure = _is_rpc_failure(e)
    except ImportError:
        rpc_failure = False
    if rpc_failure:
        _json_error("connection_failed", f"Cannot connect to chain: {redact_urls(str(e))}")
        typer.secho(f"ERROR: Cannot connect to chain: {redact_urls(str(e))}",
                    fg=typer.colors.RED, err=True)
    else:
        detail = redact_urls(str(e))
        message = f"Chain command failed: {type(e).__name__}" + (f": {detail}" if detail else "")
        _json_error("chain_error", message)
        typer.secho(f"ERROR: {message}",
                    fg=typer.colors.RED, err=True)


def _chain_command(name: str):
    """Register a chain subcommand. Errors it does not handle exit 1 with redacted text.

    With --json, the command runs in _json_mode, and those errors are JSON too.
    """
    register = chain_app.command(name)

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            with _json_mode(bool(kwargs.get("output_json"))):
                try:
                    return func(*args, **kwargs)
                except (click.exceptions.Exit, click.exceptions.Abort, click.ClickException):
                    raise
                except Exception as e:
                    _report_unexpected_chain_error(e, verbose=bool(kwargs.get("verbose")))
                    raise typer.Exit(code=1)
        return register(wrapper)

    return decorator


def _handle_insufficient_funds(
    e: "exceptions.InsufficientFundsError",
    output_json: bool = False,
    label: Optional[str] = None,
) -> None:
    """Show actionable guidance when wallet balance is too low for gas.

    `label` names the failed step of a composite command in the error line.
    """
    from .chain.provider import CHAIN_PRESETS

    balance_eth = (e.balance_wei or 0) / 1e18
    cost_eth = (e.estimated_cost_wei or 0) / 1e18

    if output_json:
        _echo_json(json.dumps(_insufficient_funds_json(e), indent=2))
        return

    if label:
        typer.secho(f"ERROR: {label}: insufficient funds for gas.", fg=typer.colors.RED, err=True)
    else:
        typer.secho("ERROR: Insufficient funds for gas.", fg=typer.colors.RED, err=True)
    typer.echo(f"  Wallet:         {e.wallet_address}", err=True)
    typer.echo(f"  Balance:        {balance_eth:.6f} ETH", err=True)
    if e.estimated_cost_wei:
        typer.echo(f"  Estimated cost: {cost_eth:.6f} ETH", err=True)

    preset = CHAIN_PRESETS.get(e.chain_name or "", {})
    faucet = preset.get("faucet_url")
    bridge = preset.get("bridge_url")
    if faucet:
        typer.echo(f"\n  Get testnet ETH: {faucet}", err=True)
    elif bridge:
        typer.echo(f"\n  Bridge ETH to Base: {bridge}", err=True)


# Exit code for a sent transaction that may still be mined (#167):
# ReceiptTimeoutError and the other TransactionOutcomeUnknownError cases
EXIT_PENDING = 3


def _unconfirmed_exit_code(e: Exception) -> int:
    """3 if the transaction may still be mined (outcome unknown, receipt timeout), else 1."""
    if isinstance(e, exceptions.TransactionOutcomeUnknownError):
        return EXIT_PENDING
    return 1


# An RPC URL that redact_url leaves whole: scheme, plain host or IP literal,
# optional port. Only such a URL is printed in a chain wait command (#290).
_PRINTABLE_RPC_URL_RE = re.compile(
    r"[a-z][a-z0-9+.-]*://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?/?"
)
_CONTRACT_ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")


def _printable_rpc_url(url: Optional[str]) -> Optional[str]:
    """The RPC URL as it can be printed in a command, or None when it can hold a secret.

    A URL with a path, query, fragment or user:password can hold a provider
    key, and its redacted form would not reach the same endpoint, so it is
    never printed.
    """
    shown = redact_url(url) if url else None
    if not shown or REDACTED in shown or not _PRINTABLE_RPC_URL_RE.fullmatch(shown):
        return None
    return shown


def _chain_setting_source(name: str, option: Optional[str] = None) -> str:
    """Where the chain setting `name` of this command came from: an option, a .env file or the environment."""
    if option and _chain_options_given.get("rpc_url" if option == "--chain-rpc" else "chain"):
        return option
    if name in (getattr(config, "DOTENV_CHAIN_SETTINGS", None) or []) and config.DOTENV_PATH:
        return f"the settings file {_sanitize_gateway_text(config.DOTENV_PATH, limit=500)}"
    return "the environment"


def _wait_command_parts(tx_hash: Optional[str], event_name: Optional[str] = None,
                        expected_count: Optional[int] = None):
    """The `chain wait` command that resumes a wait, and a note on what to set before it runs (#290).

    The command repeats the chain settings of this command as global
    options, so it checks the same chain in a new shell or another folder
    (a settings file there can still set the RPC URLs or the contract):
    --chain always, when the chain is one that --chain accepts, and
    --chain-rpc when a custom RPC URL is set and can be printed. A setting
    that no option can carry (an RPC URL that can hold a key, CHAIN_CONTRACT,
    a CHAIN_NAME that --chain does not accept) is named in the note, with
    its source; an RPC URL is never printed there.

    Returns:
        (command, note): command is None without a hash; note is None when
        nothing must be set.
    """
    if not tx_hash:
        return None, None
    from .chain.provider import CHAIN_PRESETS
    tx_hash = tx_hash if tx_hash.startswith("0x") else "0x" + tx_hash
    args = ["swarm-prov-upload"]
    to_set = []
    chain = _chain_config.get("chain")
    if chain in CHAIN_OPTION_VALUES:
        args += ["--chain", chain]
    elif chain:
        value = f"={chain}" if chain in CHAIN_PRESETS else " to the same value"
        to_set.append(f"CHAIN_NAME{value} (from {_chain_setting_source('CHAIN_NAME')})")
    rpc_url = _chain_config.get("rpc_url")
    if rpc_url:
        shown = _printable_rpc_url(rpc_url)
        if shown:
            args += ["--chain-rpc", shown]
        else:
            to_set.append(
                "CHAIN_RPC_URL to the RPC URL from "
                f"{_chain_setting_source('CHAIN_RPC_URL', '--chain-rpc')} "
                "(not shown, because it can contain a key)"
            )
    if _chain_config.get("rpc_fallbacks"):
        # Explicit fallbacks replace the preset ones; they can hold keys, so only the name is shown
        to_set.append(
            "CHAIN_RPC_URLS to the fallback RPC URLs from "
            f"{_chain_setting_source('CHAIN_RPC_URLS')} (not shown, because they can contain a key)"
        )
    contract = _chain_config.get("contract")
    preset_contract = CHAIN_PRESETS.get(chain or "", {}).get("contract_address")
    if contract and preset_contract and str(contract).lower() == preset_contract.lower():
        # The preset address: a shell without CHAIN_CONTRACT uses the same contract
        contract = None
    if contract:
        value = f"={contract}" if _CONTRACT_ADDRESS_RE.fullmatch(str(contract)) else " to the same address"
        to_set.append(f"CHAIN_CONTRACT{value} (from {_chain_setting_source('CHAIN_CONTRACT')})")
    args += ["chain", "wait", tx_hash]
    if event_name:
        args += ["--event", event_name]
        if expected_count is not None and expected_count != 1:
            args += ["--count", str(expected_count)]
    command = " ".join(shlex.quote(arg) for arg in args)
    note = None
    if to_set:
        note = "Before you run it, set these environment variables: " + "; ".join(to_set) + "."
    return command, note


def _wait_command(e: "exceptions.TransactionUnconfirmedError") -> Optional[str]:
    """The `chain wait` command that resumes the wait for e's transaction, or None without a hash."""
    return _wait_command_parts(e.tx_hash, e.event_name, e.expected_count)[0]


def _echo_wait_command(e: "exceptions.TransactionUnconfirmedError") -> None:
    """Print the `Wait for it:` line and, when settings must be set first, the note (#290)."""
    command, note = _wait_command_parts(e.tx_hash, e.event_name, e.expected_count)
    if command:
        typer.echo(f"  Wait for it: {command}", err=True)
        if note:
            typer.echo(f"  {note}", err=True)


def _replaced_cli_advice(event_name: Optional[str]) -> str:
    """The CLI wording of the check to make before a replaced write is run again (#167).

    The decision is chain.exceptions.replaced_check_kind, shared with the
    library message.
    """
    from .chain import exceptions as chain_exceptions

    kind = chain_exceptions.replaced_check_kind(event_name)
    if kind == "record":
        return "check the record with swarm-prov-upload chain get <data hash>"
    if kind == "delegate":
        return "check the delegate state or the transaction in the explorer"
    return (
        "check the transaction in the explorer, or the record with "
        "swarm-prov-upload chain get <data hash>"
    )


def _not_recorded_json(e: "exceptions.TransactionUnconfirmedError") -> dict:
    """JSON fields for a TransactionNotRecordedError, TransactionNotVerifiedError,
    TransactionOutcomeUnknownError, ReceiptTimeoutError or TransactionReplacedError."""
    if isinstance(e, exceptions.TransactionNotRecordedError):
        error = "not_recorded"
    elif isinstance(e, exceptions.ReceiptTimeoutError):
        error = "receipt_timeout"
    elif isinstance(e, exceptions.TransactionOutcomeUnknownError):
        error = "outcome_unknown"
    elif isinstance(e, exceptions.TransactionReplacedError):
        error = "replaced"
    else:
        error = "not_verified"
    data = {
        "error": error,
        "message": redact_urls(str(e)),
        "tx_hash": e.tx_hash,
        "explorer_url": e.explorer_url,
        "contract_address": e.contract_address,
        "event": e.event_name,
        "expected_count": e.expected_count,
    }
    if isinstance(e, exceptions.TransactionNotRecordedError):
        data["emitted_count"] = e.emitted_count
    elif isinstance(e, exceptions.TransactionReplacedError):
        data["nonce"] = e.nonce
    else:
        data["reason"] = redact_urls(getattr(e, "reason", None))
    if isinstance(e, exceptions.ReceiptTimeoutError):
        data["timeout"] = e.timeout
    if isinstance(e, exceptions.TransactionOutcomeUnknownError):
        # Exit 3: the command that resumes the wait, or None without a hash
        data["wait_command"], data["wait_command_note"] = _wait_command_parts(
            e.tx_hash, e.event_name, e.expected_count)
    return data


def _handle_not_recorded(
    e: "exceptions.TransactionUnconfirmedError",
    output_json: bool = False,
    label: Optional[str] = None,
    waiting: bool = False,
) -> None:
    """Report a sent transaction that is not confirmed as recorded.

    `label` names the failed step of a composite command in the error line.
    `waiting` is True for `chain wait`, which sends nothing: after a receipt
    timeout, running it again is safe, while a write must not be run again.
    """
    verified = isinstance(e, exceptions.TransactionNotRecordedError)
    if output_json:
        _echo_json(json.dumps(_not_recorded_json(e), indent=2))
        return

    prefix = f"ERROR: {label}. " if label else "ERROR: "
    if verified:
        typer.secho(
            prefix + "Not recorded. The transaction succeeded, but the contract did not "
            "emit the expected events.",
            fg=typer.colors.RED, err=True,
        )
    elif isinstance(e, exceptions.ReceiptTimeoutError):
        if isinstance(e.timeout, (int, float)) and not isinstance(e.timeout, bool):
            within = f"within {e.timeout:g} seconds"
        else:
            within = "in time"
        if waiting:
            # chain wait was only given the hash
            sent = "may have been sent"
            advice = "It may still be mined. Running chain wait again is safe: it sends nothing."
        else:
            sent = "was sent"
            advice = "It may still be mined: do not run the write again."
        typer.secho(
            prefix + f"Not confirmed yet. The transaction {sent}, but no receipt "
            f"arrived {within}. " + advice,
            fg=typer.colors.RED, err=True,
        )
        _echo_wait_command(e)
    elif isinstance(e, exceptions.TransactionReplacedError):
        typer.secho(
            prefix + "Replaced. Another transaction with the same nonce from the same "
            "address was mined instead, so this transaction will not be mined. The "
            f"other transaction may have made the same write: {_replaced_cli_advice(e.event_name)} "
            "before you run the command again.",
            fg=typer.colors.RED, err=True,
        )
        if e.nonce is not None:
            typer.echo(f"  Nonce:       {e.nonce}", err=True)
    elif isinstance(e, exceptions.TransactionOutcomeUnknownError):
        if e.explorer_url:
            check = "Check it in the explorer before you try again."
        else:
            # No explorer for this chain (for example a local node)
            check = (
                "Check whether it was recorded with swarm-prov-upload chain get "
                "<data hash> before you try again."
            )
        typer.secho(
            prefix + "Outcome unknown. The transaction may have been sent, and it is "
            "not known whether it was mined. " + check,
            fg=typer.colors.RED, err=True,
        )
        _echo_wait_command(e)
        typer.echo(f"  Reason:      {redact_urls(getattr(e, 'reason', None) or str(e))}", err=True)
    else:
        typer.secho(
            prefix + "Not verified. The transaction was mined, but its events could not "
            "be read, so it is not known whether it was recorded. Check it in the "
            "explorer before you try again.",
            fg=typer.colors.RED, err=True,
        )
        typer.echo(f"  Reason:      {redact_urls(getattr(e, 'reason', None) or str(e))}", err=True)
    typer.echo(f"  Transaction: {e.tx_hash or 'unknown'}", err=True)
    if e.explorer_url:
        typer.echo(f"  Explorer:    {e.explorer_url}", err=True)
    typer.echo(f"  Contract:    {e.contract_address}", err=True)
    if verified:
        typer.echo(
            f"  Events:      {e.emitted_count} of {e.expected_count} {e.event_name}",
            err=True,
        )
        typer.echo("  Check the contract address and chain before you try again.", err=True)


def _print_completed_steps(steps: dict) -> None:
    """List the writes of a composite command that were recorded before a failure."""
    if not steps:
        return
    typer.echo("\nCompleted before the failure:")
    for name, step in steps.items():
        typer.echo(f"  {name.capitalize()}: tx {step.tx_hash}")
        if step.explorer_url:
            typer.echo(f"    Explorer: {step.explorer_url}")


# Steps of the composite commands (`chain protect`, `chain transform
# --restrict-original`), in order. `protect` first checks the original hash
# (failed_step "verify"), which writes nothing and has no result. "anchor" appears in the JSON output only
# when it was recorded; "transform" and "restrict" always appear (null when
# not recorded).
_COMPOSITE_STEPS = ("anchor", "transform", "restrict")

_COMPOSITE_STEP_LABELS = {
    "verify": "Failed to check the original hash",
    "anchor": "Failed to anchor new hash",
    "transform": "Failed to record transformation",
    "restrict": "Failed to restrict original",
}


def _composite_json(steps: dict) -> dict:
    """JSON for the steps of a composite command, with partial_failure false."""
    output = {}
    for name in _COMPOSITE_STEPS:
        if name in steps:
            output[name] = steps[name].model_dump()
        elif name != "anchor":
            output[name] = None
    output["partial_failure"] = False
    return output


def _step_error_json(e: "exceptions.ChainError") -> dict:
    """JSON fields for a step failure that is not an unconfirmed write."""
    if isinstance(e, exceptions.InsufficientFundsError):
        return _insufficient_funds_json(e)
    if isinstance(e, exceptions.DataNotRegisteredError):
        return {"error": "not_registered", "message": str(e), "data_hash": e.data_hash}
    if isinstance(e, exceptions.ChainTransactionError):
        return {"error": "transaction_failed", "message": str(e), "tx_hash": e.tx_hash}
    if isinstance(e, exceptions.ChainConnectionError):
        return {"error": "connection_failed", "message": str(e)}
    if isinstance(e, (exceptions.DeployBlockError, exceptions.ContractCodeNotFoundError)):
        # A CHAIN_DEPLOY_BLOCK or CHAIN_CONTRACT / CHAIN_NAME that does not fit the chain (#230, #231)
        return {"error": "configuration_error", "message": str(e)}
    return {"error": "chain_error", "message": str(e)}


def _json_chain_error(e: "exceptions.ChainError") -> None:
    """With --json, print the error document for a chain error (codes as in _step_error_json)."""
    data = _step_error_json(e)
    if isinstance(e, exceptions.ChainConnectionError) and e.rpc_url:
        data["rpc_url"] = redact_url(e.rpc_url)
    _json_error(data.pop("error"), data.pop("message", str(e)), **data)


def _composite_step_failed(
    e: "exceptions.ChainError",
    step: str,
    steps: dict,
    output_json: bool = False,
    hint: Optional[str] = None,
    error_json: Optional[dict] = None,
) -> NoReturn:
    """Report a failed step of a composite command and exit.

    The exit code is 3 when the step's transaction may still be mined
    (outcome unknown, receipt timeout), and 1 otherwise (#167).

    `steps` holds the results of the steps that were recorded before the
    failure. Their transaction hashes are always reported, so a mined
    transaction is never lost from the output.

    JSON output: the step results (see `_composite_json`), "partial_failure"
    (true only if an earlier step was recorded), "failed_step", and either
    "unconfirmed" (the write was sent but is not confirmed as recorded) or
    "error" (any other failure; `error_json` replaces the default object).

    `hint` is printed after the error in text output. When the step's write
    may have happened (not verified, or outcome unknown), it is prefixed
    with "After you have checked the transaction, ".
    """
    unconfirmed = isinstance(e, exceptions.TransactionUnconfirmedError)
    if output_json:
        output = _composite_json(steps)
        output["partial_failure"] = bool(steps)
        output["failed_step"] = step
        if unconfirmed:
            output["unconfirmed"] = _not_recorded_json(e)
        else:
            output["error"] = error_json or _step_error_json(e)
        _echo_json(json.dumps(output, indent=2))
        raise typer.Exit(code=_unconfirmed_exit_code(e))

    _print_completed_steps(steps)
    label = _COMPOSITE_STEP_LABELS[step]
    if unconfirmed:
        _handle_not_recorded(e, label=label)
    elif isinstance(e, exceptions.InsufficientFundsError):
        _handle_insufficient_funds(e, label=label)
    elif isinstance(e, exceptions.ChainConnectionError):
        typer.secho(f"ERROR: {label}. Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
    else:
        typer.secho(f"ERROR: {label}: {e}", fg=typer.colors.RED, err=True)
        tx_hash = getattr(e, "tx_hash", None)
        if tx_hash:
            typer.echo(f"  Transaction: {tx_hash}", err=True)
    if hint:
        if unconfirmed and not isinstance(e, exceptions.TransactionNotRecordedError):
            # The write may have happened: check it before doing it again
            hint = hint.strip()
            hint = f"  After you have checked the transaction, {hint[:1].lower()}{hint[1:]}"
        typer.echo(hint, err=True)
    raise typer.Exit(code=_unconfirmed_exit_code(e))


@_chain_command("balance")
def chain_balance(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Show wallet balance and chain configuration.
    """
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
        result = client.balance(verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    typer.echo(f"\nChain Wallet:")
    typer.echo("-" * 40)
    typer.echo(f"  Address:  {result.address}")
    typer.echo(f"  Balance:  {result.balance_eth} ETH")
    typer.echo(f"  Chain:    {result.chain}")
    typer.echo(f"  Contract: {result.contract_address}")

    from .chain.provider import CHAIN_PRESETS
    preset = CHAIN_PRESETS.get(result.chain, {})
    faucet = preset.get("faucet_url")
    bridge = preset.get("bridge_url")
    if faucet:
        typer.echo("")
        typer.echo(f"Get testnet ETH: {faucet}")
    elif bridge:
        typer.echo("")
        typer.echo(f"Bridge ETH: {bridge}")


def _validate_owner_address(value: Optional[str]) -> Optional[str]:
    """Typer callback for --owner: a 0x-prefixed 20-byte hex address, any case."""
    if value is None:
        return None
    value = value.strip()
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        raise typer.BadParameter("must be a 0x-prefixed 40-hex-digit address.")
    return value


@_chain_command("verify")
def chain_verify(
    data_hash: Annotated[str, typer.Argument(help="Data hash (SHA-256 of the content) to verify on-chain.")],
    require_active: Annotated[bool, typer.Option(
        "--require-active",
        help="Also require the record status to be ACTIVE (exit 1 for RESTRICTED or DELETED).",
    )] = False,
    owner: Annotated[Optional[str], typer.Option(
        "--owner",
        help="Also require this owner address (case-insensitive; exit 1 if it differs).",
        callback=_validate_owner_address,
    )] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
):
    """
    Verify that a data hash is anchored on-chain.

    Prints the record's status and owner. Exit code 0 if anchored, 1 if not
    found (useful for scripting). Without --require-active and --owner, a
    RESTRICTED or DELETED record, or one with any owner, still exits 0.
    """
    try:
        client = _get_chain_client(verbose=verbose)
        record = client.get(data_hash, verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.DataNotRegisteredError:
        typer.secho(f"Not found: {data_hash} is not registered on-chain.", fg=typer.colors.YELLOW)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    status = record.status.name
    failures = []
    if require_active and status != "ACTIVE":
        failures.append(f"status is {status}, not ACTIVE (--require-active)")
    if owner is not None and record.owner.lower() != owner.lower():
        failures.append(f"owner is {record.owner}, not {owner} (--owner)")

    if failures:
        typer.secho(f"Not verified: {data_hash} is anchored on-chain, but:", fg=typer.colors.YELLOW)
        for failure in failures:
            typer.secho(f"  - {failure}", fg=typer.colors.YELLOW)
    elif status != "ACTIVE":
        # Exit 0 as before, but not called "Verified"
        typer.secho(
            f"Anchored on-chain (status: {status}): {data_hash}. "
            "The record is not ACTIVE; use --require-active to exit 1 in this case.",
            fg=typer.colors.YELLOW,
        )
    else:
        typer.secho(f"Verified: {data_hash} is anchored on-chain.", fg=typer.colors.GREEN)
    typer.echo(f"  Status: {status}")
    typer.echo(f"  Owner:  {record.owner}")
    if failures:
        raise typer.Exit(code=1)


def _norm_chain_hash(value: str) -> str:
    """A chain hash as lower-case hex without 0x, the form the chain reads return."""
    value = str(value).lower()
    return value[2:] if value.startswith("0x") else value


def _short_chain_hash(value: str) -> str:
    """A long hash shortened for the table: first 12 and last 8 characters."""
    return f"{value[:12]}...{value[-8:]}" if len(value) > 20 else value


def _chain_lineage(records) -> dict:
    """Edges and relation labels for a `chain get --follow` walk (#316).

    The walk follows children and parents, so its breadth-first order is not
    a line, and a record's position says nothing about how it relates to the
    queried hash (records[0]). This works from the edges the records carry:
    each transformation link is a parent -> child edge, and each read
    ``parents`` list gives child <- parent edges. A record at the depth limit
    has ``parents`` None: its parent edges are unknown, not absent.

    Each label states only what the known edges prove, so a missing edge can
    make a label claim less, never something false. The last three labels
    mean only that the known edges do not show the record in the queried
    hash's line: at the depth limit, an unread edge can hide that it is an
    ancestor or descendant, and a larger depth may change the label.

    - "Queried": records[0].
    - "Parent" / "Child": a direct edge to or from the queried hash. Its
      parents and links are always read, so these are complete.
    - "Ancestor" / "Descendant": a directed path of known edges.
    - "Ancestor and descendant (cycle)": a directed path both ways.
    - "Co-source of [k]": not shown by the known edges to be in the queried
      hash's line, but a direct source of record k, a descendant of it.
    - "Also derived from [k]": not shown to be in its line, but derived
      directly from record k, an ancestor of the queried hash.
    - "Related via [k]": none of the above is shown; record k is the first
      listed record it shares an edge with.

    Returns a dict with "labels" (one per record), "edges" (a list of
    (parent, child) hash pairs in a stable order) and "descriptions" (a dict
    of (parent, child) -> list of transformation descriptions).
    """
    hashes = [_norm_chain_hash(r.data_hash) for r in records]
    index = {}
    for i, h in enumerate(hashes):
        index.setdefault(h, i)

    edges = []
    descriptions = {}

    def add_edge(parent, child, description=None):
        key = (parent, child)
        if key not in descriptions:
            descriptions[key] = []
            edges.append(key)
        if description is not None and description not in descriptions[key]:
            descriptions[key].append(description)

    for h, record in zip(hashes, records):
        for t in record.transformations:
            if t.new_data_hash:
                add_edge(h, _norm_chain_hash(t.new_data_hash), t.description)
    for h, record in zip(hashes, records):
        for p in record.parents or []:
            add_edge(_norm_chain_hash(p), h)

    children, parents = {}, {}
    for p, c in edges:
        children.setdefault(p, []).append(c)
        parents.setdefault(c, []).append(p)

    def reach(start, step):
        seen, todo = set(), [start]
        while todo:
            for nxt in step.get(todo.pop(), []):
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    queried = hashes[0] if hashes else None
    down = reach(queried, children)
    up = reach(queried, parents)

    def first(candidates):
        # The 1-based table number of the first listed candidate, or None
        found = sorted(index[c] for c in candidates if c in index)
        return found[0] + 1 if found else None

    labels = []
    for i, h in enumerate(hashes):
        if i == 0:
            labels.append("Queried")
        elif h in up and h in down:
            labels.append("Ancestor and descendant (cycle)")
        elif h in up:
            labels.append("Parent" if (h, queried) in descriptions else "Ancestor")
        elif h in down:
            labels.append("Child" if (queried, h) in descriptions else "Descendant")
        else:
            k = first(c for c in children.get(h, []) if c in down)
            if k is not None:
                labels.append(f"Co-source of [{k}]")
                continue
            k = first(p for p in parents.get(h, []) if p in up)
            if k is not None:
                labels.append(f"Also derived from [{k}]")
                continue
            k = first(n for n in children.get(h, []) + parents.get(h, []) if n != h)
            labels.append(f"Related via [{k}]" if k is not None else "Related")
    return {"labels": labels, "edges": edges, "descriptions": descriptions}


@_chain_command("get")
def chain_get(
    data_hash: Annotated[str, typer.Argument(help="Data hash (SHA-256 of the content) to look up.")],
    follow: Annotated[bool, typer.Option("--follow", help="Walk the transformation chain.")] = False,
    depth: Annotated[Optional[int], typer.Option("--depth", min=1, max=50, help="Max chain depth when using --follow (1-50, default 10).")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Get the on-chain provenance record for a data hash.

    Use --follow to walk the full transformation chain.
    Use --depth to limit traversal depth.
    """
    if depth is not None and not follow:
        typer.secho("WARNING: --depth has no effect without --follow.", fg=typer.colors.YELLOW, err=True)

    if follow:
        # Chain walking mode
        try:
            client = _get_chain_client(verbose=verbose)
            chain_records = client.get_provenance_chain(data_hash, max_depth=depth, verbose=verbose)
        except typer.Exit:
            raise
        except exceptions.ChainConnectionError as e:
            _json_chain_error(e)
            _print_chain_traceback(e, verbose)
            typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
            if e.rpc_url:
                typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
            raise typer.Exit(code=1)
        except exceptions.ChainError as e:
            _json_chain_error(e)
            _print_chain_traceback(e, verbose)
            typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

        if not chain_records:
            _json_error("not_registered", f"{data_hash} is not registered on-chain.", data_hash=data_hash)
            typer.secho(f"Not found: {data_hash} is not registered on-chain.", fg=typer.colors.YELLOW)
            raise typer.Exit(code=1)

        if output_json:
            output = {
                "chain": [r.model_dump() for r in chain_records],
                "count": len(chain_records),
                # Deprecated alias of count: the number of records, not a
                # path length (#316)
                "depth": len(chain_records),
                "root": data_hash,
            }
            _echo_json(json.dumps(output, indent=2))
            return

        lineage = _chain_lineage(chain_records)
        hashes = [_norm_chain_hash(r.data_hash) for r in chain_records]
        number = {}
        for i, h in enumerate(hashes, 1):
            number.setdefault(h, i)

        def edge_text(h, description_list, missing_note):
            # "[n] hash: description", or "hash (missing_note)" outside the table
            text = f"[{number[h]}] {_short_chain_hash(h)}" if h in number else _short_chain_hash(h)
            if description_list:
                text += ": " + "; ".join(d if d else "transformation" for d in description_list)
            if h not in number:
                text += f" ({missing_note})"
            return text

        def edge_lines(title, items):
            # One edge per line, the later ones aligned under the first
            for j, item in enumerate(items):
                prefix = f"{title}: " if j == 0 else " " * (len(title) + 2)
                typer.echo(f"\u2502  {prefix}{item}")

        typer.echo(f"\nProvenance Chain ({len(chain_records)} records):")
        typer.echo("\u2550" * 35)
        typer.echo("Labels give each record's relation to the queried record [1], as shown by "
                   "the links read (a larger --depth can reveal more); \"Derived from\" and "
                   "\"Derived into\" list its recorded transformations.")

        for i, (record, h) in enumerate(zip(chain_records, hashes), 1):
            hash_short = _short_chain_hash(record.data_hash)
            owner_short = f"{record.owner[:10]}...{record.owner[-4:]}" if len(record.owner) > 14 else record.owner

            label = lineage["labels"][i - 1]
            typer.echo(f"\n\u250c\u2500\u2500\u2500 [{i}] {label} \u2500\u2500\u2500")
            typer.echo(f"\u2502  Hash:   {hash_short}")
            typer.echo(f"\u2502  Type:   {record.data_type}")
            if record.storage_ref:
                ref_short = _short_chain_hash(record.storage_ref)
                typer.echo(f"\u2502  Storage: {ref_short}")
            typer.echo(f"\u2502  Owner:  {owner_short}")
            typer.echo(f"\u2502  Status: {record.status.name}")

            # Parent edges: read only for expanded records (#170)
            if record.parents is None:
                typer.echo("\u2502  Derived from: not read (depth limit)")
            elif not record.parents:
                typer.echo("\u2502  Derived from: none")
            else:
                edge_lines("Derived from", [
                    edge_text(p, lineage["descriptions"].get((p, h)), "not walked")
                    for p in dict.fromkeys(_norm_chain_hash(p) for p in record.parents)
                ])

            # Child edges: the record's transformation links, always read
            into = []
            for t in record.transformations:
                if t.new_data_hash:
                    into.append(edge_text(_norm_chain_hash(t.new_data_hash), [t.description], "not walked"))
                else:
                    into.append(f"hash not recorded: {t.description or 'transformation'}")
            if into:
                edge_lines("Derived into", into)
            else:
                typer.echo("\u2502  Derived into: none")
            typer.echo("\u2514" + "\u2500" * 28)

        return

    # Single record mode
    try:
        client = _get_chain_client(verbose=verbose)
        record = client.get(data_hash, verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.DataNotRegisteredError:
        _json_error("not_registered", f"{data_hash} is not registered on-chain.", data_hash=data_hash)
        typer.secho(f"Not found: {data_hash} is not registered on-chain.", fg=typer.colors.YELLOW)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        # A single read does not fill parents; read them for --json (#316).
        # A failed read leaves them null (not read), never [] (no parents).
        try:
            record.parents = client.get_parents(data_hash, verbose=verbose)
        except Exception as e:
            reason = str(e) if isinstance(e, exceptions.ChainError) else redact_urls(f"{type(e).__name__}: {e}")
            typer.secho(
                f"WARNING: Could not read the parents of {data_hash}, so \"parents\" is null: {reason}",
                fg=typer.colors.YELLOW, err=True,
            )
        _echo_json(json.dumps(record.model_dump(), indent=2))
        return

    from datetime import datetime, timezone
    ts_str = datetime.fromtimestamp(record.timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    hash_short = f"{record.data_hash[:12]}...{record.data_hash[-8:]}" if len(record.data_hash) > 20 else record.data_hash
    owner_short = f"{record.owner[:10]}...{record.owner[-4:]}" if len(record.owner) > 14 else record.owner

    typer.echo(f"\nProvenance Record:")
    typer.echo("-" * 50)
    typer.echo(f"  Hash:    {hash_short}")
    typer.echo(f"  Owner:   {owner_short}")
    typer.echo(f"  Type:    {record.data_type}")
    if record.storage_ref:
        ref_short = f"{record.storage_ref[:12]}...{record.storage_ref[-8:]}" if len(record.storage_ref) > 20 else record.storage_ref
        typer.echo(f"  Storage: {ref_short}")
    typer.echo(f"  Status:  {record.status.name}")
    typer.echo(f"  Time:    {ts_str}")

    if record.transformations:
        typer.echo(f"\n  Transformations ({len(record.transformations)}):")
        for t in record.transformations:
            if t.new_data_hash:
                t_hash = f"{t.new_data_hash[:12]}..." if len(t.new_data_hash) > 12 else t.new_data_hash
                typer.echo(f"    -> {t_hash}: {t.description}")
            else:
                typer.echo(f"    - {t.description}")

    if record.accessors:
        typer.echo(f"\n  Accessors ({len(record.accessors)}):")
        for addr in record.accessors:
            addr_short = f"{addr[:10]}...{addr[-4:]}" if len(addr) > 14 else addr
            typer.echo(f"    - {addr_short}")


@_chain_command("anchor")
def chain_anchor(
    data_hash: Annotated[str, typer.Argument(help="Data hash (SHA-256 of the content) to anchor as the record key.")],
    data_type: Annotated[str, typer.Option("--type", "-t", help="Data type/category.")] = "swarm-provenance",
    storage_ref: Annotated[Optional[str], typer.Option("--storage-ref", "-s", help="Swarm reference of the uploaded content, linked to the data hash for reverse lookup (set-once).")] = None,
    owner: Annotated[Optional[str], typer.Option("--owner", help="Register on behalf of this owner address (requires delegate authorization).")] = None,
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Anchor a data hash on-chain by registering it in the DataProvenance contract.

    The data hash is the SHA-256 of the content. For an upload, it is the
    SHA-256 of the uploaded file (shasum -a 256 <file>), which is also the
    SHA256 Hash line of upload --verbose.

    Use --storage-ref to link the Swarm reference that upload printed.

    Any 64-hex value is accepted as the key, so records anchored with a Swarm
    reference as the key can still be read.

    Use --owner to register on behalf of another address (caller must be authorized delegate).
    """
    if gas is not None:
        _chain_config["gas_limit"] = gas
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
        if owner:
            result = client.anchor_for(data_hash, owner=owner, data_type=data_type, storage_ref=storage_ref, verbose=verbose)
        else:
            result = client.anchor(data_hash, data_type=data_type, storage_ref=storage_ref, verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.DataAlreadyRegisteredError as e:
        if output_json:
            from datetime import datetime, timezone
            _echo_json(json.dumps({
                "error": "already_registered",
                "message": str(e),
                "data_hash": e.data_hash,
                "owner": e.owner,
                "timestamp": e.timestamp,
                "data_type": e.data_type,
            }, indent=2))
        else:
            from datetime import datetime, timezone
            ts_str = datetime.fromtimestamp(e.timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if e.timestamp else "unknown"
            typer.secho(f"\nAlready registered: {e.data_hash}", fg=typer.colors.YELLOW)
            typer.echo(f"  Owner:   {e.owner}")
            typer.echo(f"  Type:    {e.data_type}")
            typer.echo(f"  Time:    {ts_str}")
        raise typer.Exit(code=1)
    except exceptions.InsufficientFundsError as e:
        _handle_insufficient_funds(e, output_json=output_json)
        raise typer.Exit(code=1)
    except exceptions.TransactionUnconfirmedError as e:
        _handle_not_recorded(e, output_json=output_json)
        raise typer.Exit(code=_unconfirmed_exit_code(e))
    except exceptions.ChainTransactionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
        if e.tx_hash:
            typer.echo(f"  Transaction: {e.tx_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    typer.secho(f"\nAnchored successfully!", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Hash:    {data_hash}")
    typer.echo(f"  Type:    {data_type}")
    if storage_ref:
        typer.echo(f"  Storage: {storage_ref}")
    if owner:
        typer.echo(f"  Owner:   {owner}")
    typer.echo(f"  Tx:      {result.tx_hash}")
    typer.echo(f"  Block:   {result.block_number}")
    typer.echo(f"  Gas:     {result.gas_used}")
    if result.explorer_url:
        typer.echo(f"  Explorer: {result.explorer_url}")


@_chain_command("set-storage-ref")
def chain_set_storage_ref(
    data_hash: Annotated[str, typer.Argument(help="Registered data hash.")],
    storage_ref: Annotated[str, typer.Argument(help="Swarm reference to link to the data hash.")],
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Set the storage reference for an existing on-chain record (set-once, immutable).

    Links a Swarm reference to a registered data hash for bidirectional lookup.
    """
    if gas is not None:
        _chain_config["gas_limit"] = gas
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
        result = client.set_storage_ref(data_hash, storage_ref, verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.InsufficientFundsError as e:
        _handle_insufficient_funds(e, output_json=output_json)
        raise typer.Exit(code=1)
    except exceptions.TransactionUnconfirmedError as e:
        _handle_not_recorded(e, output_json=output_json)
        raise typer.Exit(code=_unconfirmed_exit_code(e))
    except exceptions.ChainTransactionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
        if e.tx_hash:
            typer.echo(f"  Transaction: {e.tx_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    typer.secho(f"\nStorage reference linked!", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Data:    {data_hash}")
    typer.echo(f"  Storage: {storage_ref}")
    typer.echo(f"  Tx:      {result.tx_hash}")
    typer.echo(f"  Block:   {result.block_number}")
    typer.echo(f"  Gas:     {result.gas_used}")
    if result.explorer_url:
        typer.echo(f"  Explorer: {result.explorer_url}")


def _validate_tx_hash(value: str) -> str:
    """Typer callback for a transaction hash: 64 hex digits, with or without 0x."""
    value = value.strip()
    if not re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", value):
        raise typer.BadParameter("must be 64 hex digits, with or without 0x")
    return value if value.startswith("0x") else "0x" + value


def _validate_event_name(value: Optional[str]) -> Optional[str]:
    """Typer callback for --event: an event name from the DataProvenance ABI."""
    if value is None:
        return None
    from .chain.contract import abi_event_names

    names = abi_event_names()
    if value not in names:
        raise typer.BadParameter(f"unknown event {value!r}. Events: {', '.join(names)}")
    return value


@_chain_command("wait")
def chain_wait(
    tx_hash: Annotated[str, typer.Argument(help="Hash of a sent transaction.", callback=_validate_tx_hash)],
    event: Annotated[Optional[str], typer.Option("--event", help="Event the contract must emit, for example DataRegistered. Without it, only the receipt status is checked.", callback=_validate_event_name)] = None,
    count: Annotated[Optional[int], typer.Option("--count", min=1, help="Number of --event events the contract must emit (default 1).")] = None,
    timeout: Annotated[int, typer.Option("--timeout", min=1, help="Seconds to wait for the receipt.")] = 120,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Wait for a sent transaction and check its receipt.

    Use it after a write reports "Not confirmed yet", with the command that
    the write prints. It sends nothing and needs no wallet key.

    Exit codes: 0 confirmed; 1 reverted, not recorded, replaced or not
    found; 3 still pending, outcome unknown (the RPC answered the receipt
    lookup with an error), or no RPC could be reached.
    """
    if count is not None and event is None:
        raise typer.BadParameter("--count needs --event", param_hint="--count")
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=False)
        result = client.wait_for_transaction(
            tx_hash,
            expected_event=event,
            expected_count=count if count is not None else 1,
            timeout=timeout,
            verbose=verbose,
        )
    except typer.Exit:
        raise
    except exceptions.TransactionUnconfirmedError as e:
        _handle_not_recorded(e, output_json=output_json, waiting=True)
        raise typer.Exit(code=_unconfirmed_exit_code(e))
    except exceptions.TransactionNotFoundError as e:
        if output_json:
            _echo_json(json.dumps({
                "error": "not_found",
                "message": str(e),
                "tx_hash": e.tx_hash,
                "explorer_url": e.explorer_url,
            }, indent=2))
        else:
            typer.secho(
                f"ERROR: Not found. The RPC does not know transaction {e.tx_hash}, and "
                f"no receipt arrived within {timeout} seconds.",
                fg=typer.colors.RED, err=True,
            )
            if e.explorer_url:
                typer.echo(f"  Explorer:    {e.explorer_url}", err=True)
            typer.echo(
                "  Check the hash in the explorer, or check whether the write was "
                "recorded with swarm-prov-upload chain get <data hash>.",
                err=True,
            )
        raise typer.Exit(code=1)
    except exceptions.ChainTransactionError as e:
        if output_json:
            _echo_json(json.dumps(_step_error_json(e), indent=2))
        else:
            typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
            if e.tx_hash:
                typer.echo(f"  Transaction: {e.tx_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        # No RPC left during the wait: the transaction may still be pending
        _print_chain_traceback(e, verbose)
        try:
            explorer_url = client._provider.get_explorer_tx_url(tx_hash)
        except Exception:
            explorer_url = None
        if not isinstance(explorer_url, str):
            explorer_url = None
        again, again_note = _wait_command_parts(tx_hash, event, count)
        if output_json:
            _echo_json(json.dumps({
                "error": "connection_failed",
                "message": str(e),
                "tx_hash": tx_hash,
                "explorer_url": explorer_url,
                "wait_command": again,
                "wait_command_note": again_note,
            }, indent=2))
        else:
            typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
            if e.rpc_url:
                typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
            typer.echo(
                "  The transaction may still be pending: its state is unknown. Run the "
                "command again when the RPC is reachable:",
                err=True,
            )
            typer.echo(f"  {again}", err=True)
            if again_note:
                typer.echo(f"  {again_note}", err=True)
            if explorer_url:
                typer.echo(f"  Explorer:    {explorer_url}", err=True)
        raise typer.Exit(code=EXIT_PENDING)
    except exceptions.ChainError as e:
        _print_chain_traceback(e, verbose)
        if output_json:
            _echo_json(json.dumps(_step_error_json(e), indent=2))
        else:
            typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    typer.secho(f"\nConfirmed in block {result.block_number}", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Tx:      {result.tx_hash}")
    typer.echo(f"  Gas:     {result.gas_used}")
    if result.event:
        typer.echo(f"  Events:  {result.emitted_count} {result.event}")
    if result.explorer_url:
        typer.echo(f"  Explorer: {result.explorer_url}")


@_chain_command("lookup")
def chain_lookup(
    storage_ref: Annotated[str, typer.Argument(help="Swarm reference to look up.")],
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Look up a provenance record by its Swarm reference (storage reference, reverse lookup).
    """
    try:
        client = _get_chain_client(verbose=verbose)
        record = client.get_by_storage_ref(storage_ref, verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.DataNotRegisteredError:
        _json_error("not_registered", f"No record linked to storage ref {storage_ref}.", storage_ref=storage_ref)
        typer.secho(f"Not found: no record linked to storage ref {storage_ref}.", fg=typer.colors.YELLOW)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        _print_chain_traceback(e, verbose)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(record.model_dump(), indent=2))
        return

    from datetime import datetime, timezone
    ts_str = datetime.fromtimestamp(record.timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    hash_short = f"{record.data_hash[:12]}...{record.data_hash[-8:]}" if len(record.data_hash) > 20 else record.data_hash
    owner_short = f"{record.owner[:10]}...{record.owner[-4:]}" if len(record.owner) > 14 else record.owner

    typer.echo(f"\nProvenance Record (via storage ref):")
    typer.echo("-" * 50)
    typer.echo(f"  Hash:    {hash_short}")
    typer.echo(f"  Owner:   {owner_short}")
    typer.echo(f"  Type:    {record.data_type}")
    if record.storage_ref:
        ref_short = f"{record.storage_ref[:12]}...{record.storage_ref[-8:]}" if len(record.storage_ref) > 20 else record.storage_ref
        typer.echo(f"  Storage: {ref_short}")
    typer.echo(f"  Status:  {record.status.name}")
    typer.echo(f"  Time:    {ts_str}")


@_chain_command("access")
def chain_access(
    data_hash: Annotated[str, typer.Argument(help="Data hash (SHA-256 of the content) to record access for.")],
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Record that data was accessed on-chain.

    This operation is idempotent - recording access multiple times
    for the same hash and accessor is safe.
    """
    if gas is not None:
        _chain_config["gas_limit"] = gas
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
        result = client.access(data_hash, verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.InsufficientFundsError as e:
        _handle_insufficient_funds(e, output_json=output_json)
        raise typer.Exit(code=1)
    except exceptions.TransactionUnconfirmedError as e:
        _handle_not_recorded(e, output_json=output_json)
        raise typer.Exit(code=_unconfirmed_exit_code(e))
    except exceptions.ChainTransactionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
        if e.tx_hash:
            typer.echo(f"  Transaction: {e.tx_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    typer.secho(f"\nAccess recorded!", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Hash:    {data_hash}")
    typer.echo(f"  Tx:      {result.tx_hash}")
    typer.echo(f"  Block:   {result.block_number}")
    typer.echo(f"  Gas:     {result.gas_used}")
    if result.explorer_url:
        typer.echo(f"  Explorer: {result.explorer_url}")


@_chain_command("status")
def chain_status(
    data_hash: Annotated[str, typer.Argument(help="Data hash (SHA-256 of the content) to query or update status.")],
    set_status: Annotated[Optional[str], typer.Option("--set", help="Set status: active, restricted, deleted.")] = None,
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Query or set the on-chain status of a data hash.

    Without --set: shows current status.
    With --set: changes status to active, restricted, or deleted.
    """
    if gas is not None:
        _chain_config["gas_limit"] = gas
    status_map = {"active": 0, "restricted": 1, "deleted": 2}

    if set_status is not None:
        # Set status mode
        status_name = set_status.lower()
        if status_name not in status_map:
            _json_error("invalid_input", f"Invalid status '{set_status}'. Use: active, restricted, deleted.")
            typer.secho(
                f"ERROR: Invalid status '{set_status}'. Use: active, restricted, deleted.",
                fg=typer.colors.RED, err=True,
            )
            raise typer.Exit(code=1)

        try:
            client = _get_chain_client(verbose=verbose, require_wallet=True)
            result = client.set_status(data_hash, status=status_map[status_name], verbose=verbose)
        except typer.Exit:
            raise
        except exceptions.DataNotRegisteredError:
            _json_error("not_registered", f"{data_hash} is not registered on-chain.", data_hash=data_hash)
            typer.secho(f"ERROR: {data_hash} is not registered on-chain.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        except exceptions.InsufficientFundsError as e:
            _handle_insufficient_funds(e, output_json=output_json)
            raise typer.Exit(code=1)
        except exceptions.TransactionUnconfirmedError as e:
            _handle_not_recorded(e, output_json=output_json)
            raise typer.Exit(code=_unconfirmed_exit_code(e))
        except exceptions.ChainTransactionError as e:
            _json_chain_error(e)
            typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
            if e.tx_hash:
                typer.echo(f"  Transaction: {e.tx_hash}", err=True)
            raise typer.Exit(code=1)
        except exceptions.ChainConnectionError as e:
            _json_chain_error(e)
            typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
            if e.rpc_url:
                typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
            raise typer.Exit(code=1)
        except exceptions.ChainError as e:
            _json_chain_error(e)
            typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

        if output_json:
            _echo_json(json.dumps(result.model_dump(), indent=2))
            return

        typer.secho(f"\nStatus updated!", fg=typer.colors.GREEN, bold=True)
        typer.echo(f"  Hash:    {data_hash}")
        typer.echo(f"  Status:  {status_name.upper()}")
        typer.echo(f"  Tx:      {result.tx_hash}")
        typer.echo(f"  Block:   {result.block_number}")
        typer.echo(f"  Gas:     {result.gas_used}")
        if result.explorer_url:
            typer.echo(f"  Explorer: {result.explorer_url}")
    else:
        # Query status mode
        try:
            client = _get_chain_client(verbose=verbose)
            record = client.get(data_hash, verbose=verbose)
        except typer.Exit:
            raise
        except exceptions.DataNotRegisteredError:
            _json_error("not_registered", f"{data_hash} is not registered on-chain.", data_hash=data_hash)
            typer.secho(f"Not found: {data_hash} is not registered on-chain.", fg=typer.colors.YELLOW)
            raise typer.Exit(code=1)
        except exceptions.ChainConnectionError as e:
            _json_chain_error(e)
            _print_chain_traceback(e, verbose)
            typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
            if e.rpc_url:
                typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
            raise typer.Exit(code=1)
        except exceptions.ChainError as e:
            _json_chain_error(e)
            _print_chain_traceback(e, verbose)
            typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

        if output_json:
            _echo_json(json.dumps({"hash": data_hash, "status": record.status.name}, indent=2))
            return

        hash_short = f"{data_hash[:12]}...{data_hash[-8:]}" if len(data_hash) > 20 else data_hash
        typer.echo(f"\nStatus: {hash_short}")
        typer.echo(f"  Status: {record.status.name}")


@_chain_command("transfer")
def chain_transfer(
    data_hash: Annotated[str, typer.Argument(help="Data hash (SHA-256 of the content) to transfer.")],
    to: Annotated[str, typer.Option("--to", help="New owner address.")],
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Transfer ownership of a data hash to a new address.
    """
    if gas is not None:
        _chain_config["gas_limit"] = gas
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
        result = client.transfer_ownership(data_hash, new_owner=to, verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.InsufficientFundsError as e:
        _handle_insufficient_funds(e, output_json=output_json)
        raise typer.Exit(code=1)
    except exceptions.TransactionUnconfirmedError as e:
        _handle_not_recorded(e, output_json=output_json)
        raise typer.Exit(code=_unconfirmed_exit_code(e))
    except exceptions.ChainTransactionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
        if e.tx_hash:
            typer.echo(f"  Transaction: {e.tx_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    to_short = f"{to[:10]}...{to[-4:]}" if len(to) > 14 else to
    typer.secho(f"\nOwnership transferred!", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Hash:    {data_hash}")
    typer.echo(f"  New owner: {to_short}")
    typer.echo(f"  Tx:      {result.tx_hash}")
    typer.echo(f"  Block:   {result.block_number}")
    typer.echo(f"  Gas:     {result.gas_used}")
    if result.explorer_url:
        typer.echo(f"  Explorer: {result.explorer_url}")


@_chain_command("delegate")
def chain_delegate(
    address: Annotated[str, typer.Argument(help="Delegate address to authorize or revoke.")],
    authorize: Annotated[bool, typer.Option("--authorize", help="Authorize this delegate.")] = False,
    revoke: Annotated[bool, typer.Option("--revoke", help="Revoke this delegate.")] = False,
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Authorize or revoke a delegate address.

    A delegate can anchor data on behalf of the caller.
    Must provide exactly one of --authorize or --revoke.
    """
    if gas is not None:
        _chain_config["gas_limit"] = gas
    if authorize == revoke:
        _json_error("invalid_input", "Specify exactly one of --authorize or --revoke.")
        typer.secho(
            "ERROR: Specify exactly one of --authorize or --revoke.",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=1)

    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
        result = client.set_delegate(delegate=address, authorized=authorize, verbose=verbose)
    except typer.Exit:
        raise
    except exceptions.InsufficientFundsError as e:
        _handle_insufficient_funds(e, output_json=output_json)
        raise typer.Exit(code=1)
    except exceptions.TransactionUnconfirmedError as e:
        _handle_not_recorded(e, output_json=output_json)
        raise typer.Exit(code=_unconfirmed_exit_code(e))
    except exceptions.ChainTransactionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
        if e.tx_hash:
            typer.echo(f"  Transaction: {e.tx_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    action = "authorized" if authorize else "revoked"
    addr_short = f"{address[:10]}...{address[-4:]}" if len(address) > 14 else address
    typer.secho(f"\nDelegate {action}!", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Address: {addr_short}")
    typer.echo(f"  Tx:      {result.tx_hash}")
    typer.echo(f"  Block:   {result.block_number}")
    typer.echo(f"  Gas:     {result.gas_used}")
    if result.explorer_url:
        typer.echo(f"  Explorer: {result.explorer_url}")


@_chain_command("transform")
def chain_transform(
    original_hash: Annotated[str, typer.Argument(help="Data hash of the original data.")],
    new_hash: Annotated[str, typer.Argument(help="Data hash of the transformed data.")],
    description: Annotated[str, typer.Option("--description", "-d", help="Description of the transformation.")] = "",
    restrict_original: Annotated[bool, typer.Option("--restrict-original", help="Set original hash status to RESTRICTED after transform.")] = False,
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Record a data transformation on-chain, linking original to new hash.

    The original hash must already be anchored on-chain.
    Use --restrict-original to automatically restrict the original after transform.
    """
    if gas is not None:
        _chain_config["gas_limit"] = gas
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
        try:
            result = client.transform(original_hash, new_hash, description=description, verbose=verbose)
        except exceptions.ChainError as e:
            # With --restrict-original this is the first step of a composite
            # command. "Not registered" keeps its own text (with the anchor
            # hint), but with --json it is reported in the composite format.
            not_registered = isinstance(e, exceptions.DataNotRegisteredError)
            if restrict_original and (output_json or not not_registered):
                _composite_step_failed(e, "transform", {}, output_json=output_json)
            raise
    except typer.Exit:
        raise
    except exceptions.DataNotRegisteredError as e:
        _json_error("not_registered", "Original hash is not registered on-chain.",
                    data_hash=e.data_hash or original_hash)
        typer.secho(f"ERROR: Original hash is not registered on-chain.", fg=typer.colors.RED, err=True)
        typer.echo(f"  Anchor it first: swarm-prov-upload chain anchor {e.data_hash or original_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.InsufficientFundsError as e:
        _handle_insufficient_funds(e, output_json=output_json)
        raise typer.Exit(code=1)
    except exceptions.TransactionUnconfirmedError as e:
        _handle_not_recorded(e, output_json=output_json)
        raise typer.Exit(code=_unconfirmed_exit_code(e))
    except exceptions.ChainTransactionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
        if e.tx_hash:
            typer.echo(f"  Transaction: {e.tx_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    # Optionally restrict original
    status_result = None
    if restrict_original:
        try:
            status_result = client.set_status(original_hash, status=1, verbose=verbose)
        except exceptions.ChainError as e:
            _composite_step_failed(
                e, "restrict", {"transform": result}, output_json=output_json,
                hint=f"  Restrict manually: swarm-prov-upload chain status {original_hash} --set restricted",
            )

    if output_json:
        if restrict_original:
            combined = _composite_json({"transform": result, "restrict": status_result})
            _echo_json(json.dumps(combined, indent=2))
        else:
            _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    typer.secho(f"\nTransformation recorded!", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Original: {original_hash}")
    typer.echo(f"  New:      {new_hash}")
    if description:
        typer.echo(f"  Desc:     {description}")
    typer.echo(f"  Tx:       {result.tx_hash}")
    typer.echo(f"  Block:    {result.block_number}")
    typer.echo(f"  Gas:      {result.gas_used}")
    if result.explorer_url:
        typer.echo(f"  Explorer: {result.explorer_url}")

    if status_result:
        typer.secho(f"\nOriginal hash restricted!", fg=typer.colors.GREEN)
        typer.echo(f"  Hash:    {original_hash}")
        typer.echo(f"  Status:  RESTRICTED")
        typer.echo(f"  Tx:      {status_result.tx_hash}")


@_chain_command("protect")
def chain_protect(
    original_hash: Annotated[str, typer.Argument(help="Data hash of the original data to protect.")],
    new_hash: Annotated[str, typer.Argument(help="Data hash of the replacement/transformed data.")],
    description: Annotated[str, typer.Option("--description", "-d", help="Description of the transformation.")] = "",
    anchor_new: Annotated[bool, typer.Option("--anchor-new", help="Anchor the new hash if not already registered.")] = False,
    data_type: Annotated[str, typer.Option("--type", "-t", help="Data type for anchoring new hash.")] = "swarm-provenance",
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Protect original data by replacing it with a new version.

    This composite command:
    1. Verifies original is registered and ACTIVE
    2. Optionally anchors the new hash (--anchor-new)
    3. Records the transformation (original -> new)
    4. Sets original status to RESTRICTED
    """
    if gas is not None:
        _chain_config["gas_limit"] = gas
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
    except typer.Exit:
        raise

    results = {}

    # Step 1: Verify original is registered and ACTIVE
    try:
        record = client.get(original_hash, verbose=verbose)
    except exceptions.ChainError as e:
        if not isinstance(e, exceptions.DataNotRegisteredError):
            _print_chain_traceback(e, verbose)
        if output_json:
            _composite_step_failed(e, "verify", results, output_json=True)
        if isinstance(e, exceptions.DataNotRegisteredError):
            typer.secho(f"ERROR: Original hash is not registered on-chain.", fg=typer.colors.RED, err=True)
            typer.echo(f"  Anchor it first: swarm-prov-upload chain anchor {original_hash}", err=True)
        elif isinstance(e, exceptions.ChainConnectionError):
            typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        else:
            typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    from .models import DataStatusEnum
    if record.status != DataStatusEnum.ACTIVE:
        message = f"Original hash status is {record.status.name}, expected ACTIVE."
        if output_json:
            _composite_step_failed(
                exceptions.ChainValidationError(message), "verify", results, output_json=True,
                error_json={"error": "not_active", "message": message, "status": record.status.name},
            )
        typer.secho(
            f"ERROR: Original hash status is {record.status.name}, expected ACTIVE.",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=1)

    # Step 2: Optionally anchor new hash
    if anchor_new:
        try:
            anchor_result = client.anchor(new_hash, data_type=data_type, verbose=verbose)
            results["anchor"] = anchor_result
            if not output_json:
                typer.secho(f"New hash anchored.", fg=typer.colors.GREEN)
        except exceptions.DataAlreadyRegisteredError:
            # Already anchored is fine for protect — continue with transform
            if not output_json:
                typer.secho(f"New hash already anchored, continuing.", fg=typer.colors.YELLOW)
        except exceptions.ChainError as e:
            _print_chain_traceback(e, verbose)
            _composite_step_failed(e, "anchor", results, output_json=output_json)

    # Step 3: Record transformation
    try:
        transform_result = client.transform(original_hash, new_hash, description=description, verbose=verbose)
        results["transform"] = transform_result
        if not output_json:
            typer.secho(f"Transformation recorded.", fg=typer.colors.GREEN)
    except exceptions.ChainError as e:
        _composite_step_failed(e, "transform", results, output_json=output_json)

    # Step 4: Restrict original
    try:
        status_result = client.set_status(original_hash, status=1, verbose=verbose)
        results["restrict"] = status_result
        if not output_json:
            typer.secho(f"Original hash restricted.", fg=typer.colors.GREEN)
    except exceptions.ChainError as e:
        _composite_step_failed(
            e, "restrict", results, output_json=output_json,
            hint=f"  Restrict manually: swarm-prov-upload chain status {original_hash} --set restricted",
        )

    if output_json:
        _echo_json(json.dumps(_composite_json(results), indent=2))
        return

    typer.secho(f"\nProtect complete!", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Original:  {original_hash} -> RESTRICTED")
    typer.echo(f"  New:       {new_hash}")
    if description:
        typer.echo(f"  Desc:      {description}")


@_chain_command("merge")
def chain_merge(
    hashes: Annotated[List[str], typer.Argument(help="Source data hashes followed by the new (merged) data hash. Minimum 3 values (2 sources + 1 new).")],
    description: Annotated[str, typer.Option("--description", "-d", help="Description of the merge.")] = "",
    data_type: Annotated[str, typer.Option("--type", "-t", help="Data type for the merged result.")] = "merged",
    gas: Annotated[Optional[int], typer.Option("--gas", min=config.MIN_GAS_LIMIT, help=_GAS_HELP)] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose output.")] = False,
    output_json: Annotated[bool, typer.Option("--json", help="Output as JSON.")] = False,
):
    """
    Record an N-to-1 merge transformation on-chain.

    Provide 2+ source hashes followed by the new (merged) hash as positional arguments.
    All source hashes must already be anchored on-chain.

    Example: swarm-prov-upload chain merge <hash1> <hash2> <new_hash> -d "Merged datasets"
    """
    if len(hashes) < 3:
        _json_error("invalid_input", "Need at least 3 hashes: 2+ source hashes and 1 new hash.")
        typer.secho(
            "ERROR: Need at least 3 hashes: 2+ source hashes and 1 new hash.",
            fg=typer.colors.RED, err=True,
        )
        typer.echo("Usage: swarm-prov-upload chain merge <source1> <source2> [<source3>...] <new_hash>", err=True)
        raise typer.Exit(code=1)

    source_hashes = hashes[:-1]
    new_hash = hashes[-1]

    if gas is not None:
        _chain_config["gas_limit"] = gas
    try:
        client = _get_chain_client(verbose=verbose, require_wallet=True)
        result = client.merge_transform(
            source_hashes=source_hashes,
            new_hash=new_hash,
            description=description,
            new_data_type=data_type,
            verbose=verbose,
        )
    except typer.Exit:
        raise
    except exceptions.DataNotRegisteredError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Source hash is not registered on-chain.", fg=typer.colors.RED, err=True)
        if e.data_hash:
            typer.echo(f"  Hash: {e.data_hash}", err=True)
        typer.echo(f"  Anchor source hashes first: swarm-prov-upload chain anchor <hash>", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainValidationError as e:
        _json_error("invalid_input", f"Validation failed: {e}")
        typer.secho(f"ERROR: Validation failed: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    except exceptions.InsufficientFundsError as e:
        _handle_insufficient_funds(e, output_json=output_json)
        raise typer.Exit(code=1)
    except exceptions.TransactionUnconfirmedError as e:
        _handle_not_recorded(e, output_json=output_json)
        raise typer.Exit(code=_unconfirmed_exit_code(e))
    except exceptions.ChainTransactionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Transaction failed: {e}", fg=typer.colors.RED, err=True)
        if e.tx_hash:
            typer.echo(f"  Transaction: {e.tx_hash}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainConnectionError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: Cannot connect to chain: {e}", fg=typer.colors.RED, err=True)
        if e.rpc_url:
            typer.echo(f"  RPC URL: {redact_url(e.rpc_url)}", err=True)
        raise typer.Exit(code=1)
    except exceptions.ChainError as e:
        _json_chain_error(e)
        typer.secho(f"ERROR: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    if output_json:
        _echo_json(json.dumps(result.model_dump(), indent=2))
        return

    typer.secho(f"\nMerge transformation recorded!", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"  Sources: {len(source_hashes)}")
    for i, sh in enumerate(source_hashes, 1):
        typer.echo(f"    {i}. {sh}")
    typer.echo(f"  New:     {new_hash}")
    if description:
        typer.echo(f"  Desc:    {description}")
    typer.echo(f"  Type:    {data_type}")
    typer.echo(f"  Tx:      {result.tx_hash}")
    typer.echo(f"  Block:   {result.block_number}")
    typer.echo(f"  Gas:     {result.gas_used}")
    if result.explorer_url:
        typer.echo(f"  Explorer: {result.explorer_url}")


@app.callback()
def main(
    ctx: typer.Context,
    version: Annotated[Optional[bool], typer.Option(
        "--version", "-V",
        help="Show version and exit.",
        callback=_version_callback,
        is_eager=True,
    )] = None,
    backend: Annotated[Optional[str], typer.Option(
        "--backend", "-b",
        help="Backend to use: 'gateway' (default) or 'local'"
    )] = None,
    gateway_url: Annotated[Optional[str], typer.Option(
        "--gateway-url",
        help="Gateway URL (when backend=gateway).",
        show_default=redact_gateway_url(config.GATEWAY_URL),  # shown in --help (#144), redacted (#275)
    )] = None,
    x402: Annotated[Optional[bool], typer.Option(
        "--x402/--no-x402",
        show_default=False,
        help="Enable x402 pay-per-request payments (USDC on Base chain). --no-x402 overrides X402_ENABLED."
    )] = None,
    auto_pay: Annotated[Optional[bool], typer.Option(
        "--auto-pay/--no-auto-pay",
        show_default=False,
        help="Auto-pay without prompting, up to the per-payment limit. --no-auto-pay overrides X402_AUTO_PAY. "
             "On Base mainnet it needs a limit above 0 from X402_MAX_AUTO_PAY_USD or --max-pay; "
             "the built-in 1.00 does not count."
    )] = None,
    max_pay: Annotated[Optional[str], typer.Option(
        "--max-pay",
        metavar="FLOAT",  # kept as written, then parsed exactly (#152)
        help="Maximum auto-pay amount in USD per payment, used only with auto-pay (--auto-pay or X402_AUTO_PAY=true). "
             "Mainnet auto-pay needs it above 0, not the built-in 1.00.",
        show_default=_max_pay_help_default(),  # X402_MAX_AUTO_PAY_USD, as x402 status shows it (#144)
    )] = None,
    x402_network: Annotated[Optional[str], typer.Option(
        "--x402-network",
        help="x402 network: 'base-sepolia' (test USDC, staging gateway) or 'base' (real USDC, the default gateway); CAIP-2 ids eip155:84532 / eip155:8453 also work.",
        # X402_NETWORK, normalized (#144); unset, it follows the gateway (#257)
        show_default=(_x402_config["network"]
                      or "follows the gateway: base for the default gateway, base-sepolia for others"),
    )] = None,
    chain: Annotated[Optional[str], typer.Option(
        "--chain",
        help="Blockchain for on-chain anchoring: 'base-sepolia' (testnet) or 'base' (mainnet).",
        show_default=config.CHAIN_NAME,
    )] = None,
    chain_rpc: Annotated[Optional[str], typer.Option(
        "--chain-rpc",
        help="Custom RPC URL for blockchain connection."
    )] = None,
    idempotency_key: Annotated[Optional[str], typer.Option(
        "--idempotency-key",
        help="Idempotency-Key for this command's paid requests. Pass the key printed by a "
             "failed run to repeat it: a gateway that supports the key answers from the first "
             "result instead of charging again.",
        show_default="a new random key per command",
    )] = None,
    free: Annotated[Optional[bool], typer.Option(
        "--free/--no-free",
        show_default=False,
        help="Use gateway free tier (X-Payment-Mode: free, rate-limited). --no-free overrides FREE_TIER."
    )] = None,
    x402_protocol: Annotated[Optional[str], typer.Option(
        "--x402-protocol",
        metavar="[auto|v1|v2]",
        help="x402 version to pay with: 'auto' uses v2 when the gateway offers it, else v1; "
             "'v1' or 'v2' pays only with that version and refuses a payment request that "
             "does not offer it. Overrides X402_PROTOCOL.",
        show_default=config.X402_PROTOCOL,
    )] = None,
):
    """
    CLI for data provenance on Swarm: upload, notary-sign, verify and anchor records on-chain.

    By default uses the provenance gateway (no local Bee node required).
    Use --backend local for direct Bee node communication.

    For pay-per-request mode, use --x402 to enable x402 payments.
    Requires X402_PRIVATE_KEY environment variable (or the variable named by
    X402_PRIVATE_KEY_ENV, or the legacy SWARM_X402_PRIVATE_KEY; see docs/x402-setup.md).

    For testing/development, use --free for rate-limited free tier access.
    """
    _x402_session.update(spent=0, payments=0, reported=False,
                         idempotency_key=None, idempotency_key_given=False)
    if config.DOTENV_PATH:
        shown_path = _sanitize_gateway_text(config.DOTENV_PATH, limit=500)
        typer.echo(f"Loaded settings from {shown_path}", err=True)
        if config.DOTENV_PAYMENT_SETTINGS:
            typer.secho(f"Payment settings taken from that file: {', '.join(config.DOTENV_PAYMENT_SETTINGS)}",
                        fg=typer.colors.YELLOW, err=True)
        # A setting that --chain or --chain-rpc replaces in this command does not take effect
        overridden = {name for name, option in (("CHAIN_NAME", chain), ("CHAIN_RPC_URL", chain_rpc)) if option}
        chain_settings = [name for name in config.DOTENV_CHAIN_SETTINGS if name not in overridden]
        if chain_settings:
            typer.secho(f"Chain settings taken from that file: {', '.join(chain_settings)}",
                        fg=typer.colors.YELLOW, err=True)
    _chain_options_given.update(chain=False, rpc_url=False)
    if idempotency_key is not None:
        if not is_valid_idempotency_key(idempotency_key):
            _json_error("invalid_input", "--idempotency-key must be 1-255 printable ASCII characters.")
            typer.secho("ERROR: --idempotency-key must be 1-255 printable ASCII characters.",
                        fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        _x402_session.update(idempotency_key=idempotency_key, idempotency_key_given=True)
    _backend_config.pop("_http_warning_shown", None)
    _unused_stamp.update(id=None, how=None)
    # A command that fails after paying still says what it paid, and which
    # stamp it already holds (callbacks run in reverse order: stamp first).
    ctx.call_on_close(lambda: _echo_x402_spent(err=True))
    ctx.call_on_close(_echo_unused_stamp_hint)

    if backend:
        if backend not in ("gateway", "local"):
            _json_error("invalid_input", f"Invalid backend '{backend}'. Use 'gateway' or 'local'.")
            typer.secho(f"ERROR: Invalid backend '{backend}'. Use 'gateway' or 'local'.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        _backend_config["backend"] = backend

    if gateway_url:
        _backend_config["gateway_url"] = gateway_url

    # x402 configuration
    if x402 is not None:
        _x402_config["enabled"] = x402
    if auto_pay is not None:
        _x402_config["auto_pay"] = auto_pay
    if max_pay is not None:
        _x402_config["max_auto_pay_usd"] = max_pay
        _x402_config["max_auto_pay_set"] = True
    if x402_network:
        network = normalize_network(x402_network)
        if network not in ("base-sepolia", "base"):
            _json_error("invalid_input", f"Invalid x402 network '{x402_network}'. Use 'base-sepolia' or "
                        "'base' (or 'eip155:84532' or 'eip155:8453').")
            typer.secho(f"ERROR: Invalid x402 network '{x402_network}'. Use 'base-sepolia' or 'base' "
                        "(or 'eip155:84532' or 'eip155:8453').", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        _x402_config["network"] = network
        _x402_config["network_source"] = "--x402-network"

    # Free tier configuration
    if free is not None:
        _backend_config["free_tier"] = free

    # A --max-pay that is not a finite number of 0 or more is an error here.
    # X402_MAX_AUTO_PAY_USD is checked when a paying client is built, so
    # x402 status and --help still work with a bad value.
    if max_pay is not None:
        _check_auto_pay_limit("--max-pay")

    # x402 protocol (#249). X402_PROTOCOL is checked when a paying client is built.
    if x402_protocol is not None:
        from .core.x402_client import INVALID_PROTOCOL_MESSAGE, parse_protocol
        if parse_protocol(x402_protocol) is None:
            message = f"Invalid --x402-protocol: {INVALID_PROTOCOL_MESSAGE}."
            _json_error("invalid_input", message)
            typer.secho(f"ERROR: {message}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        _x402_config["protocol"] = parse_protocol(x402_protocol)

    # Chain configuration
    if chain:
        if chain not in ("base-sepolia", "base"):
            _json_error("invalid_input", f"Invalid chain '{chain}'. Use 'base-sepolia' or 'base'.")
            typer.secho(f"ERROR: Invalid chain '{chain}'. Use 'base-sepolia' or 'base'.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
        _chain_config["chain"] = chain
        _chain_options_given["chain"] = True
    if chain_rpc:
        _chain_config["rpc_url"] = chain_rpc
        _chain_options_given["rpc_url"] = True

if __name__ == "__main__":
     app()
