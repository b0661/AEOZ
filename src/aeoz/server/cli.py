import argparse

from aeoz.utils.stringutil import str2bool


def cli_argument_parser() -> argparse.ArgumentParser:
    """Build the argument parser of the AEOZ application."""
    parser = argparse.ArgumentParser(description="Start the AEOZ application.")

    parser.add_argument(
        "--host",
        type=str,
        help="Host for the AEOZ application (default: value from config)",
    )
    parser.add_argument(
        "--port",
        type=int,
        help="Port for the AEOZ application (default: value from config)",
    )
    parser.add_argument(
        "--log_level",
        "--log-level",
        type=str,
        default="none",
        help='Log level for the server console. Options: "critical", "error", "warning", "info", "debug", "trace" (default: "none")',
    )
    parser.add_argument(
        "--reload",
        type=str2bool,
        default=None,
        help="Enable or disable auto-reload. Useful for development. Options: True or False (default: value from config)",
    )
    parser.add_argument(
        "--startup_aeozdash",
        # Deprecated name, kept for existing scripts.
        "--startup_eosdash",
        type=str2bool,
        default=None,
        help="Enable or disable automatic AEOZdash startup. Options: True or False (default: value from config)",
    )
    parser.add_argument(
        "--mdns_enabled",
        type=str2bool,
        default=None,
        help="Enable or disable the mDNS/DNS-SD announcement of the AEOZ application on the local network. Options: True or False (default: value from config, which defaults to False)",
    )
    parser.add_argument(
        "--mdns_host",
        type=str,
        help="IP address to announce via mDNS instead of the address the AEOZ application listens on (default: value from config)",
    )
    parser.add_argument(
        "--run_as_user",
        type=str,
        help="The unprivileged user account the AEOZ application shall switch to after performing root-level startup tasks.",
    )
    return parser


def cli_parse_args(
    argv: list[str] | None = None,
) -> tuple[argparse.Namespace, list[str]]:
    """Parse command-line arguments of the AEOZ application.

    This function parses known EOS-specific command-line arguments and
    returns any remaining unknown arguments unmodified. Unknown arguments
    can be forwarded to other subsystems (e.g. Uvicorn).

    If ``argv`` is ``None``, arguments are read from ``sys.argv[1:]``.
    If ``argv`` is provided, it is used instead.

    Args:
        argv: Optional list of command-line arguments to parse. If omitted,
            the arguments are taken from ``sys.argv[1:]``.

    Returns:
        A tuple containing:
        - A namespace with the parsed arguments.
        - A list of unparsed (unknown) command-line arguments.
    """
    args, args_unknown = cli_argument_parser().parse_known_args(argv)
    return args, args_unknown
