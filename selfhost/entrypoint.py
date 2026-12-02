"""Read-only owner receipt guard before the real events entrypoint."""
import hashlib
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import runpy
import sys


INBOX_ARGS = (
    "-m", "uvicorn", "controlplane_events.http_inbox:create_app",
    "--factory", "--host",
)
MAINTENANCE_MODULES = frozenset({
    "controlplane_events.migrate",
    "controlplane_events.test_cleanup",
})


def select_command(argv):
    if not argv or argv[0] not in {"python", "/app/.venv/bin/python", sys.executable}:
        raise ValueError("Expected the Events image interpreter")
    args = argv[1:]
    if args[:1] == ["-I"]:
        args = args[1:]
    if args[:2] == list(INBOX_ARGS[:2]):
        if (
            tuple(args[:-3]) != INBOX_ARGS or args[-2] != "--port"
            or not re.fullmatch(r"[0-9]{1,5}", args[-1])
        ):
            raise ValueError("Expected the documented Events inbox command")
        port = int(args[-1])
        if not 1 <= port <= 65535:
            raise ValueError("Invalid Events inbox port")
        try:
            host = IPv4Address(args[-3])
        except ValueError as exc:
            raise ValueError("Invalid Events inbox address") from exc
        return "uvicorn", [str(host), str(port)]
    if len(args) >= 2 and args[0] == "-m" and args[1] in MAINTENANCE_MODULES:
        return args[1], args[2:]
    raise ValueError("Expected an Events owner command")


def verify(url):
    from sqlalchemy import create_engine,inspect,text
    from controlplane_events.owner_schema import COMMON_DDL
    from controlplane_events.store import normalize_sync_url
    baseline_path=Path('/opt/events-owner/owner-migrations/migrations/0001.sql')
    receipt=json.loads(Path('/opt/events-owner/runtime-receipt.json').read_text())
    if hashlib.sha256(baseline_path.read_bytes()).hexdigest()!=receipt['source_resource_sha256']['owner-migrations/migrations/0001.sql']:
        raise ValueError('Events baseline bytes differ from the image receipt')
    baseline=baseline_path.read_text()
    expected=hashlib.sha256((COMMON_DDL+baseline).encode()).hexdigest()
    required=set(re.findall(r'CREATE TABLE\s+(?:IF NOT EXISTS\s+)?"?([a-z_][a-z_0-9]*)',baseline,re.I))
    required|={'owner_schema_version','service_tenants'}
    engine=create_engine(normalize_sync_url(url),connect_args={'connect_timeout':10})
    try:
        with engine.begin() as db:
            db.execute(text('SET TRANSACTION READ ONLY'))
            schema=db.scalar(text('SELECT current_schema()'))
            if not schema or schema=='public':raise ValueError('Provision a events-owned schema')
            if db.scalar(text('SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user')):
                raise ValueError('Events runtime requires a nonprivileged database role')
            tables=set(inspect(db).get_table_names(schema=schema))
            if required-tables:raise ValueError('Events-owned schema is incomplete')
            mode=os.environ.get('EVENTS_LEGACY_LOG_FORWARD', '0')
            if mode not in ('0', '1'):raise ValueError('Invalid compatibility mode')
            if mode == '1':
                if not db.scalar(text("SELECT has_table_privilege(current_user,'public.controlplane_events','INSERT')")):
                    raise ValueError('Legacy log append authority is missing')
                sequence=db.scalar(text("SELECT pg_get_serial_sequence('public.controlplane_events','id')"))
                if sequence and not db.scalar(text("SELECT has_sequence_privilege(current_user,:seq,'USAGE')"), {'seq':sequence}):
                    raise ValueError('Legacy log sequence authority is missing')
            if db.execute(text('SELECT revision,sha256 FROM owner_schema_version')).all()!=[('0001_owner_schema',expected)] :
                raise ValueError('Events baseline receipt differs from the image')
    finally:engine.dispose()


def main():
    module, args = select_command(sys.argv[1:])
    if os.environ.get('DATABASE_URL_FILE'):
        os.environ['DATABASE_URL']=Path(os.environ['DATABASE_URL_FILE']).read_text().strip()
    url=os.environ.get('DATABASE_URL','').strip()
    if not url:raise ValueError('DATABASE_URL is required')
    verify(url)
    if module == "uvicorn":
        import uvicorn

        uvicorn.run(
            "controlplane_events.http_inbox:create_app",
            factory=True, host=args[0], port=int(args[1]),
        )
        return

    original_args = sys.argv
    sys.argv = [module, *args]
    try:
        if module == "controlplane_events.migrate":
            runpy.run_module("controlplane_events.migrate", run_name="__main__", alter_sys=True)
        else:
            runpy.run_module("controlplane_events.test_cleanup", run_name="__main__", alter_sys=True)
    finally:
        sys.argv = original_args


if __name__=='__main__':
    try:main()
    except Exception:raise SystemExit('Events owner startup verification failed; details withheld') from None
