from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional, TextIO

from gmake2cmake import config as config_module
from gmake2cmake import introspection, introspection_parser, introspection_reconcile
from gmake2cmake.cmake import emitter as cmake_emitter
from gmake2cmake.constants import (
    DEFAULT_OUTPUT_DIR,
    DEFAULT_PROJECT_NAME,
    DEFAULT_SOURCE_DIR,
    REPORT_JSON_FILENAME,
    REPORT_MD_FILENAME,
)
from gmake2cmake.diagnostics import DiagnosticCollector, add, exit_code, to_console
from gmake2cmake.fs import FileSystemAdapter, LocalFS
from gmake2cmake.ir import builder as ir_builder
from gmake2cmake.ir.unknowns import UnknownConstruct, UnknownConstructFactory
from gmake2cmake.ir.unknowns import to_dict as unknown_to_dict
from gmake2cmake.logging_config import log_timed_block, setup_logging
from gmake2cmake.make import discovery, evaluator
from gmake2cmake.make import parser as make_parser
from gmake2cmake.markdown_reporter import MarkdownReporter
from gmake2cmake.ml import ModelManager
from gmake2cmake.profiling import disable_profiling, enable_profiling, get_metrics
from gmake2cmake.validation import validate_cli_args


@dataclass
class CLIArgs:
    """Parsed command-line arguments for gmake2cmake.

    Attributes:
        source_dir: Root directory containing Makefiles to convert
        entry_makefile: Optional specific Makefile to start conversion from
        output_dir: Directory where CMakeLists.txt will be written
        config_path: Optional path to YAML configuration file
        dry_run: If True, compute outputs without writing files
        report: If True, write JSON diagnostics and markdown report
        verbose: Verbosity level (0=quiet, 1=warnings, 2=info, 3+=debug)
        strict: If True, treat unknown config keys as errors
        processes: Optional number of processes for parallel operations
        with_packaging: If True, generate install/export/package files
        log_file: Optional path to write structured logs
        log_max_bytes: Max bytes before rotating log file
        log_backup_count: Number of rotated log files to keep
        log_rotate_when: Optional timed rotation unit (e.g., midnight, H)
        log_rotate_interval: Interval multiplier for timed rotation
        syslog_address: Optional syslog destination (path or host:port)
        validate_config: If True, validate config and exit without conversion
    """

    source_dir: Path
    entry_makefile: Optional[str]
    output_dir: Path
    config_path: Optional[Path]
    dry_run: bool
    report: bool
    verbose: int
    strict: bool
    processes: Optional[int]
    with_packaging: bool
    log_file: Optional[Path] = None
    log_max_bytes: int = 0
    log_backup_count: int = 3
    log_rotate_when: Optional[str] = None
    log_rotate_interval: int = 1
    syslog_address: Optional[str] = None
    profile: bool = False
    validate_config: bool = False
    use_make_introspection: bool = False
    enable_ml: bool = False
    model_path: Optional[str] = None


@dataclass
class RunContext:
    """Execution context passed through the pipeline.

    Attributes:
        args: Parsed command-line arguments
    config: Configuration model loaded from YAML
    diagnostics: Collector for diagnostic messages and errors
    filesystem: File system adapter (for testing/modularity)
    now: Callable that returns current datetime
    unknown_constructs: List of constructs that could not be handled
    unknown_factory: Factory for creating UnknownConstruct instances
    correlation_id: Correlation ID used for tracing logs
    """

    args: CLIArgs
    config: config_module.ConfigModel
    diagnostics: DiagnosticCollector
    filesystem: FileSystemAdapter
    now: Callable[[], datetime]
    unknown_constructs: list[UnknownConstruct] = field(default_factory=list)
    unknown_factory: UnknownConstructFactory = field(default_factory=UnknownConstructFactory)
    model_manager: ModelManager = field(default_factory=ModelManager)
    correlation_id: str = ""
    introspection_dump: Optional[str] = None
    introspection_summary: Optional["IntrospectionSummary"] = None


@dataclass
class IntrospectionSummary:
    enabled: bool
    targets_total: int = 0
    validated_count: int = 0
    modified_count: int = 0
    mismatch_count: int = 0
    failure_count: int = 0
    added_count: int = 0

    def to_dict(self) -> dict:
        return {
            "introspection_enabled": bool(self.enabled),
            "targets_total": int(self.targets_total),
            "validated_count": int(self.validated_count),
            "modified_count": int(self.modified_count),
            "mismatch_count": int(self.mismatch_count),
            "failure_count": int(self.failure_count),
            "added_count": int(self.added_count),
        }


def parse_args(argv: list[str]) -> CLIArgs:
    """Parse and return command-line arguments.

    Provides comprehensive help text and examples for gmake2cmake usage.

    Args:
        argv: Command-line arguments to parse (typically sys.argv[1:])

    Returns:
        CLIArgs instance with parsed arguments

    Raises:
        ValueError: If required arguments are invalid
    """
    parser = argparse.ArgumentParser(
        prog="gmake2cmake",
        add_help=True,
        description="Convert GNU Make projects to CMake",
        epilog="""
Examples:
  gmake2cmake --source-dir . --output-dir cmake-out
  gmake2cmake -f src/Makefile -vv --config config.yaml
  gmake2cmake --dry-run --report --with-packaging
  gmake2cmake --profile --log-file debug.log
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--source-dir",
        default=DEFAULT_SOURCE_DIR,
        help="Root directory containing Makefiles (default: %(default)s)",
    )
    parser.add_argument(
        "-f",
        "--entry-makefile",
        dest="entry_makefile",
        help="Specific Makefile to start from (e.g., Makefile, makefile.gnu)",
    )
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write generated CMakeLists.txt files (default: %(default)s)",
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        help="Path to YAML configuration file for conversion settings",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview outputs without writing files",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Write JSON diagnostics and markdown report (report.json, report.md)",
    )
    parser.add_argument(
        "--with-packaging",
        action="store_true",
        help="Generate install/export/package CMake rules",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase verbosity: -v (warn), -vv (info), -vvv (debug)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat unknown config keys as errors",
    )
    parser.add_argument(
        "--processes",
        type=int,
        help="Number of parallel processes to use (default: auto-detect)",
    )
    parser.add_argument(
        "--log-file",
        dest="log_file",
        help="Write structured logs to file (in addition to console)",
    )
    parser.add_argument(
        "--log-max-bytes",
        dest="log_max_bytes",
        type=int,
        default=0,
        help="Rotate log file after this many bytes (0 disables size-based rotation)",
    )
    parser.add_argument(
        "--log-backup-count",
        dest="log_backup_count",
        type=int,
        default=3,
        help="Number of rotated log files to keep (default: %(default)s)",
    )
    parser.add_argument(
        "--log-rotate-when",
        dest="log_rotate_when",
        help="Timed rotation unit (e.g., midnight, H). Disabled by default.",
    )
    parser.add_argument(
        "--log-rotate-interval",
        dest="log_rotate_interval",
        type=int,
        default=1,
        help="Interval for timed rotation (default: %(default)s)",
    )
    parser.add_argument(
        "--syslog-address",
        dest="syslog_address",
        help="Optional syslog destination (path or host:port)",
    )
    parser.add_argument(
        "--profile",
        action="store_true",
        help="Collect and report performance metrics for pipeline stages",
    )
    parser.add_argument(
        "--validate-config",
        action="store_true",
        help="Validate configuration file and exit without conversion",
    )
    parser.add_argument(
        "--use-make-introspection",
        action="store_true",
        help="Opt-in to GNU make introspection (runs 'make -pn' in source_dir)",
    )
    parser.add_argument(
        "--enable-ml",
        action="store_true",
        help="Enable Machine Learning features (requires gmake2cmake[ml])",
    )
    parser.add_argument(
        "--model-path",
        dest="model_path",
        help="Path to the ML model directory/file",
    )
    parsed = parser.parse_args(argv)
    if not str(parsed.source_dir):
        raise ValueError("source_dir cannot be empty")
    if not str(parsed.output_dir):
        raise ValueError("output_dir cannot be empty")
    return CLIArgs(
        source_dir=Path(parsed.source_dir).expanduser().resolve(),
        entry_makefile=parsed.entry_makefile,
        output_dir=Path(parsed.output_dir).expanduser().resolve(),
        config_path=Path(parsed.config_path).expanduser().resolve() if parsed.config_path else None,
        dry_run=bool(parsed.dry_run),
        report=bool(parsed.report),
        verbose=int(parsed.verbose),
        strict=bool(parsed.strict),
        processes=parsed.processes,
        with_packaging=bool(parsed.with_packaging),
        log_file=Path(parsed.log_file).expanduser().resolve() if parsed.log_file else None,
        log_max_bytes=int(parsed.log_max_bytes),
        log_backup_count=int(parsed.log_backup_count),
        log_rotate_when=parsed.log_rotate_when,
        log_rotate_interval=int(parsed.log_rotate_interval),
        syslog_address=parsed.syslog_address,
        profile=bool(parsed.profile),
        validate_config=bool(parsed.validate_config),
        use_make_introspection=bool(parsed.use_make_introspection),
        enable_ml=bool(parsed.enable_ml),
        model_path=parsed.model_path,
    )


def handle_exception(exc: Exception, diagnostics: DiagnosticCollector) -> None:
    """Handle unhandled exceptions by recording them as diagnostics.

    Args:
        exc: The exception that was raised
        diagnostics: Collector to add error diagnostic to

    Raises:
        KeyboardInterrupt: Re-raised without recording as diagnostic

    Returns:
        None
    """
    if isinstance(exc, KeyboardInterrupt):  # pragma: no cover - passthrough
        raise
    add(diagnostics, "ERROR", "CLI_UNHANDLED", f"Unhandled exception: {exc}")


def _normalize_syslog_address(raw: Optional[str]) -> Optional[str | tuple[str, int]]:
    if not raw:
        return None
    if raw.startswith("/") or raw.startswith("@"):
        return raw
    if ":" in raw:
        host, _, port_str = raw.rpartition(":")
        try:
            return (host, int(port_str))
        except ValueError:
            return raw
    return raw


def _make_in_path() -> bool:
    from shutil import which
    return which("make") is not None


def run(
    argv: list[str],
    *,
    fs: Optional[FileSystemAdapter] = None,
    now: Optional[Callable[[], datetime]] = None,
    pipeline_fn: Optional[Callable[[RunContext], None]] = None,
) -> int:
    args, early_diag = _parse_cli_args(argv)
    if args is None and early_diag is not None:
        to_console(early_diag, stream=_stdout(), verbose=True)
        return exit_code(early_diag)
    diagnostics = DiagnosticCollector()
    fs = fs or LocalFS()
    now = now or datetime.utcnow
    syslog_address = _normalize_syslog_address(args.syslog_address)
    validate_cli_args(args, diagnostics)
    if args.use_make_introspection and not _make_in_path():
        add(diagnostics, "ERROR", "CLI_UNHANDLED", "GNU make not found in PATH; introspection requires 'make'")
    if exit_code(diagnostics) != 0:
        to_console(diagnostics, stream=_stdout(), verbose=True)
        return exit_code(diagnostics)
    correlation_id = setup_logging(
        verbosity=args.verbose,
        log_file=args.log_file,
        max_bytes=args.log_max_bytes,
        backup_count=args.log_backup_count,
        rotate_when=args.log_rotate_when,
        rotate_interval=args.log_rotate_interval,
        syslog_address=syslog_address,
    )
    if args.profile:
        enable_profiling()
    config = config_module.load_and_merge(args, diagnostics, fs)

    model_manager = ModelManager()
    if args.enable_ml or args.model_path:
        if args.model_path:
            model_manager.load(args.model_path)
        elif args.enable_ml:
            add(diagnostics, "WARN", "ML_NO_MODEL", "ML enabled but no model path provided. Use --model-path.")

    unknown_factory = UnknownConstructFactory(model_manager=model_manager)

    ctx = RunContext(
        args=args,
        config=config,
        diagnostics=diagnostics,
        filesystem=fs,
        now=now,
        correlation_id=correlation_id,
        model_manager=model_manager,
        unknown_factory=unknown_factory,
    )

    if args.validate_config:
        return _handle_validate_config(ctx)

    _execute_pipeline(ctx, diagnostics, pipeline_fn)
    if args.profile:
        _emit_profile_summary()
    summary = _make_introspection_summary(ctx)
    if args.verbose and summary.enabled:
        logging.getLogger("gmake2cmake.pipeline").info(
            "introspection summary",
            extra={"event": "introspection_summary", **summary.to_dict()},
        )
    if args.report:
        project_name = ctx.config.project_name or ctx.args.source_dir.name or DEFAULT_PROJECT_NAME
        _write_report(
            args.output_dir,
            diagnostics,
            fs,
            ctx.unknown_constructs,
            project_name=project_name,
            introspection_summary=summary,
        )
    to_console(diagnostics, stream=_stdout(), verbose=bool(args.verbose), unknown_count=len(ctx.unknown_constructs))
    return exit_code(diagnostics)


def _parse_cli_args(argv: list[str]) -> CLIArgs:
    try:
        return parse_args(argv), None
    except ValueError as exc:
        diagnostics = DiagnosticCollector()
        handle_exception(exc, diagnostics)
        return None, diagnostics


def _handle_validate_config(ctx: RunContext) -> int:
    to_console(ctx.diagnostics, stream=_stdout(), verbose=bool(ctx.args.verbose))
    if exit_code(ctx.diagnostics) == 0:
        _stdout().write("Configuration is valid.\n")
    return exit_code(ctx.diagnostics)


def _execute_pipeline(ctx: RunContext, diagnostics: DiagnosticCollector, pipeline_fn: Optional[Callable[[RunContext], None]]) -> None:
    try:
        if pipeline_fn:
            try:
                pipeline_fn(ctx)
            except KeyboardInterrupt:  # pragma: no cover - passthrough
                raise
            except Exception as exc:  # pragma: no cover - unexpected pipeline error path
                handle_exception(exc, diagnostics)
        else:
            _default_pipeline(ctx)
    finally:
        if ctx.args.profile:
            _emit_profile_summary()


def _emit_profile_summary() -> None:
    disable_profiling()
    metrics = get_metrics()
    if metrics.stage_timings:
        to_console(DiagnosticCollector(), stream=_stdout(), verbose=False)  # Empty line
        logger = logging.getLogger("gmake2cmake.profile")
        logger.info(metrics.get_summary())


def _default_pipeline(ctx: RunContext) -> None:
    if ctx.args.use_make_introspection:
        with log_timed_block("introspection", verbosity=ctx.args.verbose):
            result = introspection.run(ctx.args.source_dir, ctx.diagnostics)
        ctx.introspection_dump = result.stdout
    with log_timed_block("discover", verbosity=ctx.args.verbose):
        graph, contents = discovery.discover(
            ctx.args.source_dir, ctx.args.entry_makefile, ctx.filesystem, ctx.diagnostics
        )
    if exit_code(ctx.diagnostics) != 0:
        return
    for content in contents:
        _process_file(content, ctx)


def _process_file(content, ctx: RunContext) -> None:
    _parse_file(content, ctx)
    if exit_code(ctx.diagnostics) != 0:
        return
    facts = _evaluate_file(content, ctx)
    ir_result = _build_ir(facts, ctx)
    if exit_code(ctx.diagnostics) != 0 or ir_result.project is None:
        return
    _emit_targets(content.path, ir_result, ctx)


def _parse_file(content, ctx: RunContext) -> None:
    with log_timed_block(f"parse:{content.path}", verbosity=ctx.args.verbose):
        parse_result = make_parser.parse_makefile(
            content.content, content.path, unknown_factory=ctx.unknown_factory
        )
    for diag in parse_result.diagnostics:
        add(ctx.diagnostics, diag["severity"], diag["code"], diag["message"], diag.get("location"))
    if parse_result.unknown_constructs:
        ctx.unknown_constructs.extend(parse_result.unknown_constructs)
    content.parse_result = parse_result


def _evaluate_file(content, ctx: RunContext):
    with log_timed_block(f"evaluate:{content.path}", verbosity=ctx.args.verbose):
        return evaluator.evaluate_ast(
            content.parse_result.ast,
            evaluator.VariableEnv(),
            ctx.config,
            ctx.diagnostics,
            unknown_factory=ctx.unknown_factory,
        )


def _build_ir(facts, ctx: RunContext):
    with log_timed_block("build", verbosity=ctx.args.verbose):
        result = ir_builder.build_project(facts, ctx.config, ctx.diagnostics)
    if ctx.introspection_dump:
        data = introspection_parser.parse_dump(ctx.introspection_dump)
        result.project = introspection_reconcile.reconcile(result.project, data, ctx.diagnostics)
    ctx.introspection_summary = _compute_introspection_summary(
        ctx.args.use_make_introspection, result.project, ctx.diagnostics
    )
    return result


def _emit_targets(path: str, ir_result, ctx: RunContext) -> None:
    if ir_result.project.unknown_constructs:
        ctx.unknown_constructs.extend(ir_result.project.unknown_constructs)
    with log_timed_block(f"emit:{path}", verbosity=ctx.args.verbose):
        options = cmake_emitter.EmitOptions(
            dry_run=ctx.args.dry_run,
            packaging=ctx.config.packaging_enabled,
            namespace=ctx.config.namespace or (ctx.config.project_name or DEFAULT_PROJECT_NAME),
        )
        emit_result = cmake_emitter.emit(
            ir_result.project,
            ctx.args.output_dir,
            options=options,
            fs=ctx.filesystem,
            diagnostics=ctx.diagnostics,
            unknown_factory=ctx.unknown_factory,
            model_manager=ctx.model_manager,
        )
    if emit_result.unknown_constructs:
        ctx.unknown_constructs.extend(emit_result.unknown_constructs)


def _count_diagnostics(diagnostics: DiagnosticCollector, codes: set[str]) -> int:
    return sum(1 for d in diagnostics.diagnostics if d.code in codes)


def _compute_introspection_summary(
    enabled: bool,
    project,
    diagnostics: DiagnosticCollector,
) -> IntrospectionSummary:
    mismatch_count = _count_diagnostics(diagnostics, {"INTROSPECTION_MISMATCH"})
    failure_count = _count_diagnostics(diagnostics, {"INTROSPECTION_FAILED", "INTROSPECTION_TIMEOUT"})
    if not enabled or project is None:
        return IntrospectionSummary(
            enabled=enabled,
            mismatch_count=mismatch_count,
            failure_count=failure_count,
        )

    targets_total = len(project.targets)
    validated_count = sum(1 for t in project.targets if getattr(t, "validated_by_introspection", False))
    added_count = sum(1 for t in project.targets if getattr(t, "origin", "static") == "introspection")
    modified_count = sum(
        1
        for t in project.targets
        if (
            getattr(t, "origin", "static") == "introspection"
            or (
                getattr(t, "origin", "static") == "static"
                and getattr(t, "introspection_commands", [])
                and not getattr(t, "validated_by_introspection", False)
            )
        )
    )

    return IntrospectionSummary(
        enabled=enabled,
        targets_total=targets_total,
        validated_count=validated_count,
        modified_count=modified_count,
        mismatch_count=mismatch_count,
        failure_count=failure_count,
        added_count=added_count,
    )


def _serialize_diagnostics(diagnostics: DiagnosticCollector) -> list[dict]:
    """Serialize diagnostics to JSON-compatible format."""
    def _normalize_location(loc: Optional[str]) -> str:
        if not loc:
            return ""
        return str(loc)

    return [
        {
            "severity": d.severity,
            "code": d.code,
            "message": d.message,
            "location": _normalize_location(d.location),
            "origin": d.origin or "",
            "line": d.line or "",
        }
        for d in diagnostics.diagnostics
    ]


def _make_introspection_summary(ctx: RunContext) -> IntrospectionSummary:
    mismatch_count = _count_diagnostics(ctx.diagnostics, {"INTROSPECTION_MISMATCH"})
    failure_count = _count_diagnostics(ctx.diagnostics, {"INTROSPECTION_FAILED", "INTROSPECTION_TIMEOUT"})
    if ctx.introspection_summary is None:
        return IntrospectionSummary(
            enabled=ctx.args.use_make_introspection,
            mismatch_count=mismatch_count,
            failure_count=failure_count,
        )

    summary = ctx.introspection_summary
    return IntrospectionSummary(
        enabled=ctx.args.use_make_introspection,
        targets_total=summary.targets_total,
        validated_count=summary.validated_count,
        modified_count=summary.modified_count,
        mismatch_count=mismatch_count,
        failure_count=failure_count,
        added_count=summary.added_count,
    )


def _write_report(
    output_dir: Path,
    diagnostics: DiagnosticCollector,
    fs: FileSystemAdapter,
    unknowns: list[UnknownConstruct],
    *,
    project_name: str,
    introspection_summary: Optional[IntrospectionSummary] = None,
) -> None:
    report_path = output_dir / REPORT_JSON_FILENAME
    markdown_path = output_dir / REPORT_MD_FILENAME
    diag_payload = _serialize_diagnostics(diagnostics)
    unknown_payload = [unknown_to_dict(u) for u in unknowns]
    summary = introspection_summary or IntrospectionSummary(enabled=False)
    introspection_payload = summary.to_dict()
    json_report = {
        "diagnostics": diag_payload,
        "unknown_constructs": unknown_payload,
        "introspection": introspection_payload,
    }
    reporter = MarkdownReporter(project_name)
    markdown = reporter.generate_report(diagnostics, unknowns, introspection_summary=introspection_payload)
    try:
        fs.makedirs(report_path.parent)
        fs.write_text(report_path, json.dumps(json_report, sort_keys=True))
        fs.write_text(markdown_path, markdown)
    except (IOError, OSError) as exc:  # pragma: no cover - IO error path
        add(diagnostics, "ERROR", "REPORT_WRITE_FAIL", f"Failed to write report: {exc}")
    except (TypeError, ValueError) as exc:  # pragma: no cover - serialization error path
        add(diagnostics, "ERROR", "REPORT_SERIALIZE_FAIL", f"Failed to serialize report: {exc}")


def _stdout() -> TextIO:
    """Return the standard output stream.

    Returns:
        sys.stdout as a TextIO stream for output operations.
    """
    return sys.stdout


def main() -> None:
    code = run(sys.argv[1:])
    raise SystemExit(code)
