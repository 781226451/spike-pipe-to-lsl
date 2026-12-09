"""Headless bridge entry point."""

import argparse
import sys
from threading import Event

from .acquisition import AcquisitionConfig, run_acquisition
from .capture import Capture
from .lsl_output import RelayWorker
from .protocols import STRATEGIES
from .transport import default_pipe_name


def relay_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--pipe-name", default=default_pipe_name())
    parser.add_argument("--protocol", choices=("auto", *STRATEGIES), default="auto")
    parser.add_argument("--cli-bin-ms", type=float, default=20)
    parser.add_argument("--lsl-name", default="spike_counts")
    parser.add_argument("--source-id")
    parser.add_argument("--capture-file", default="auto", help="JSONL path, auto, or an empty string to disable")
    parser.add_argument("--reconnect-delay", type=float, default=1)
    parser.add_argument("--duration", type=float, default=0)
    parser.add_argument("--max-windows", type=int, default=0)
    parser.add_argument("--max-message-bytes", type=int, default=16 * 1024 * 1024)


def relay(args: argparse.Namespace) -> int:
    from pylsl import local_clock

    config = AcquisitionConfig(
        args.pipe_name, args.protocol, args.cli_bin_ms, args.reconnect_delay,
        args.max_message_bytes, args.duration, args.max_windows,
    )
    stop = Event()
    output = RelayWorker(
        args.lsl_name, source_id=args.source_id, on_failure=stop.set,
        on_outlet=lambda event: print(f"Publishing {event.name} and {event.name}_metadata", flush=True),
    )
    capture = Capture(args.capture_file, config, lambda error: print(error, file=sys.stderr))

    def accept(batch):
        output.offer(batch)
        capture.batch(batch)

    def status(event):
        if event.state == "reconnecting":
            output.offer(None)
        capture.status(event)
        print(f"{event.state}: {event.message}", file=sys.stderr, flush=True)

    try:
        run_acquisition(config, stop, accept, clock=local_clock, on_status=status, on_frame=capture.frame)
    except KeyboardInterrupt:
        stop.set()
    finally:
        capture.close()
        output.finish(drain=True)
        output.join(10)
    result = output.status
    if output.alive:
        output.finish(drain=False)
        raise RuntimeError("Timed out waiting for the LSL relay to finish")
    if result.error:
        raise RuntimeError(result.error)
    print(f"Published {result.windows} windows" + (f" to {result.name}" if result.name else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Forward Named Pipe spike counts over LSL")
    commands = parser.add_subparsers(dest="command")
    gui = commands.add_parser("gui", help="Open the Qt Quick viewer (default)")
    gui.add_argument("--simulate", action="store_true", help="Open the viewer and start a simulated pipe")
    relay_parser(commands.add_parser("relay", help="Run the bridge without a GUI"))
    simulate = commands.add_parser("simulate", help="Run a standalone synthetic upstream pipe")
    simulate.add_argument("--protocol", choices=("cli", "motorbci"), default="motorbci")
    simulate.add_argument("--pipe-name", help="Use this name instead of a unique generated test pipe")
    args = parser.parse_args(argv)
    try:
        if args.command == "relay":
            return relay(args)
        if args.command == "simulate":
            from .simulator import serve, simulation_name

            pipe_name = args.pipe_name or simulation_name(args.protocol)
            print(pipe_name, flush=True)
            try:
                serve(pipe_name, Event(), args.protocol)
            except KeyboardInterrupt:
                pass
            return 0
        from .ui import main as gui_main

        return gui_main(simulate=getattr(args, "simulate", False))
    except (ValueError, OSError, RuntimeError, ImportError) as exc:
        print(f"namedpipe-lsl: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
