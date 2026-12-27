"""CLI entry point for textrun."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from textrun import __version__
from textrun.config import detect_profile, load_config
from textrun.pipeline import Pipeline


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # Third-party libs probe multiple backends internally and log every
    # failed probe (with tracebacks) at DEBUG. That is noise for us.
    for name in ("pyscreenshot", "easyprocess", "PIL", "pyautogui", "pyscreeze"):
        logging.getLogger(name).setLevel(logging.WARNING)


def parse_region(value: str) -> tuple[int, int, int, int]:
    """Parse 'x,y,w,h' into a tuple of ints."""
    parts = value.split(",")
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(f"Region must be x,y,w,h (got {value!r})")
    try:
        x, y, width, height = (int(part) for part in parts)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Region values must be integers (got {value!r})"
        )
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError("Region width and height must be positive")
    return x, y, width, height


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="textrun",
        description="Generalized text reader with OCR and TTS",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=None,
        help="Path to config file (default: ~/.config/textrun/config.toml)",
    )
    parser.add_argument(
        "-p",
        "--profile",
        default=None,
        help="Profile to use (default: auto-detect session type)",
    )
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="List available profiles and exit",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Launch the configuration GUI",
    )
    parser.add_argument(
        "--shortcuts",
        action="store_true",
        help=("Daemon-like: register the global shortcuts and wait, no window shown"),
    )
    parser.add_argument(
        "--install-desktop",
        action="store_true",
        help=(
            "Install .desktop entry and icon so global shortcuts register "
            "under 'textrun' instead of the launching terminal"
        ),
    )
    parser.add_argument(
        "--region",
        type=parse_region,
        default=None,
        metavar="X,Y,W,H",
        help=(
            "Screen region to capture in logical desktop coordinates "
            "(e.g. 100,200,800,600). Note: the GUI saves logical coords plus "
            "monitor geometry for mixed-DPI cropping."
        ),
    )
    parser.add_argument(
        "--no-tts",
        action="store_true",
        help="Disable text-to-speech output",
    )
    parser.add_argument(
        "--scroll-amount",
        type=int,
        default=None,
        help="Override scroll amount (wheel clicks)",
    )
    parser.add_argument(
        "--max-scrolls",
        type=int,
        default=None,
        help="Override max scroll attempts",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Save extracted text to file instead of stdout",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logging(args.verbose)
    profile = args.profile or detect_profile()

    if args.gui or args.shortcuts:
        try:
            from textrun.gui.main_window import run_gui, run_shortcuts_daemon
        except ImportError as exc:  # pragma: no cover - broken install only
            print(f"GUI unavailable (broken install?): {exc}", file=sys.stderr)
            sys.exit(1)
        config = load_config(args.config, profile=profile)
        if args.shortcuts:
            run_shortcuts_daemon(config)
        else:
            run_gui(config)
        sys.exit(0)

    if args.list_profiles:
        cfg = load_config(args.config, profile="global")
        for p in cfg.list_profiles():
            print(p)
        sys.exit(0)

    if args.install_desktop:
        from textrun.desktop import install_desktop_files

        for p in install_desktop_files():
            print(f"Installed: {p}")
        print(
            "Launch textrun from your app menu so global shortcuts "
            "register under 'textrun' instead of your terminal."
        )
        sys.exit(0)

    overrides: dict = {}
    if args.no_tts:
        overrides["tts_enabled"] = False
    if args.scroll_amount is not None:
        overrides["scroll_amount"] = args.scroll_amount
    if args.max_scrolls is not None:
        overrides["max_scroll_attempts"] = args.max_scrolls
    if args.region is not None:
        x, y, w, h = args.region
        overrides["region"] = {"x": x, "y": y, "width": w, "height": h}

    config = load_config(args.config, profile=profile)
    if overrides:
        config._profile_data.update(overrides)

    logger = logging.getLogger("textrun")
    logger.info("Using profile: %s", config.profile)

    pipeline = Pipeline(config)
    try:
        text = pipeline.run()
    finally:
        pipeline.close()

    if text or not pipeline.last_error:
        if args.output:
            args.output.write_text(text, encoding="utf-8")
            logger.info("Text saved to %s", args.output)
        else:
            print(text)
    if pipeline.last_error:
        sys.exit(1)


if __name__ == "__main__":
    main()
