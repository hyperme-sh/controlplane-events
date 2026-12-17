"""Run the exact image with isolated owner-role PostgreSQL and no provider egress."""
from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time
import uuid
from urllib.parse import urlencode

PG='postgres:17.12@sha256:2c8b5bd9fc09bfde001dd6a6f7cd19294a20be098d555b64c945a1de8a233a49'
OWNER_GUARD_REFUSAL = 'Events owner startup verification failed; details withheld'


def call(command,**kwargs):
    p=subprocess.run(command,text=True,capture_output=True,timeout=kwargs.pop('timeout',120),**kwargs)
    if p.returncode:
        raise RuntimeError('Isolated runtime command failed: '+p.stderr[-1500:])
    return p.stdout


def write_fixture(path, contents, *, container_readable=False):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as file:
        file.write(contents)
        file.flush()
        if container_readable:
            # Only the fixture owner and the group supplied to its container
            # may read the files. The parent directory stays private.
            os.fchmod(file.fileno(), 0o440)
    return path


def inspect_local_image(reference: str) -> tuple[str, dict]:
    """Resolve the requested image once before starting any containers."""
    selector = re.fullmatch(r'(?:[A-Za-z0-9]|\[[0-9A-Fa-f:]+\])[A-Za-z0-9_.:/@-]*', reference)
    if selector is None:
        raise ValueError('Expected a Docker image reference or ID')
    images = json.loads(call(['docker', 'image', 'inspect', '--', selector.group()]))
    if not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict):
        raise ValueError('Expected exactly one local image')
    image = images[0]
    image_id = image.get('Id')
    if not isinstance(image_id, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
        raise ValueError('Expected an immutable local image ID')
    return image_id, image


def check_owner_guard(image_id, network, env_file, *, expect_refusal):
    # This command goes through the image entrypoint and exits after printing help.
    result = subprocess.run(
        ['docker', 'run', '--rm', '--pull', 'never', '--network', network, '--read-only',
         '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--env-file', str(env_file),
         '--', image_id, '/app/.venv/bin/python', '-m', 'controlplane_events.migrate', '--help'],
        capture_output=True, text=True, timeout=30,
    )
    if expect_refusal:
        if result.returncode != 1 or OWNER_GUARD_REFUSAL not in result.stderr.splitlines():
            raise ValueError('Expected an explicit Events owner guard refusal')
    elif result.returncode != 0:
        raise ValueError('Events owner guard rejected the valid fixture')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image');parser.add_argument('--prototype',action='store_true')
    parser.add_argument('--wheel',type=Path,required=True)
    args=parser.parse_args()
    image_id, image = inspect_local_image(args.image)
    prefix='events-runtime-'+uuid.uuid4().hex[:10]
    network=prefix+'-net';postgres=prefix+'-db';app=prefix+'-app';password=secrets.token_hex(24)
    settings={};created_network=False
    with tempfile.TemporaryDirectory(prefix='events-runtime-') as folder:
        root=Path(folder)
        def envfile(name,values):
            return write_fixture(root / name, ''.join(k+'='+v+'\n' for k,v in values.items()))
        url='postgresql+psycopg://events_owner:'+password+'@database:5432/postgres'
        owner_file=write_fixture(root/'owner.url', url, container_readable=True)
        producers=write_fixture(root/'producers.json', json.dumps({'payment-service':'disposable-producer'}), container_readable=True)
        fixture_gid=str(owner_file.stat().st_gid)
        app_env=envfile('app.env',{'DATABASE_URL_FILE':'/run/owner.url','EVENT_PRODUCER_TOKENS_FILE':'/run/producers.json','EVENTS_LEGACY_LOG_FORWARD':'1'})
        def sql(query):return call(['docker','exec','-i',postgres,'psql','-U','postgres','-d','postgres','-v','ON_ERROR_STOP=1','-At'],input=query).strip()
        def migrate(module):
            return call(['docker','run','--rm','--pull','never','--network',network,'--user',str(os.getuid())+':'+str(os.getgid()),
                '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--mount','type=bind,src='+str(owner_file)+',dst=/run/owner.url,readonly',
                '--entrypoint','/app/.venv/bin/python','--',image_id,'-m',module,'--database-url-file','/run/owner.url'])
        try:
            call(['docker','network','create','--internal',network]);created_network=True
            call(['docker','run','--rm','-d','--name',postgres,'--network',network,'--network-alias','database',
                '--memory','1g','--pids-limit','256','--tmpfs','/var/lib/postgresql/data:rw','--env','POSTGRES_PASSWORD',PG],
                env={**os.environ, 'POSTGRES_PASSWORD': password})
            for _ in range(80):
                p=subprocess.run(['docker','exec',postgres,'pg_isready','-h','127.0.0.1','-U','postgres'],capture_output=True)
                if p.returncode==0:break
                time.sleep(.25)
            else:raise RuntimeError('Disposable PostgreSQL failed readiness')
            sql("CREATE ROLE events_owner LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD '"+password+"'; CREATE SCHEMA events_owned AUTHORIZATION events_owner; ALTER ROLE events_owner SET search_path TO events_owned,public;")
            sql('CREATE TABLE public.controlplane_events (id bigserial PRIMARY KEY, event_type text, tenant_id uuid, envelope jsonb); GRANT INSERT ON public.controlplane_events TO events_owner; GRANT USAGE ON SEQUENCE public.controlplane_events_id_seq TO events_owner;')
            migrate('controlplane_events.migrate')
            # Replay must validate the same receipts without recreating the owner.
            migrate('controlplane_events.migrate')
            call(['docker','run','--rm','-d','--pull','never','--name',app,'--network',network,
                  '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--memory','1g','--pids-limit','256',
                  '--group-add',fixture_gid,
                  '--tmpfs','/tmp:rw,noexec,nosuid,nodev,uid=65532,gid=65532,mode=0700',
                  '--mount','type=bind,src='+str(owner_file)+',dst=/run/owner.url,readonly',
                  '--mount','type=bind,src='+str(producers)+',dst=/run/producers.json,readonly','--env-file',str(app_env),'--',image_id])
            probe="import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready',timeout=2).read(); print('ready')"
            for _ in range(60):
                p=subprocess.run(['docker','exec',app,'/app/.venv/bin/python','-c',probe],capture_output=True,text=True,timeout=8)
                if p.returncode==0:break
                info=json.loads(call(['docker','inspect',app]))[0]
                if not info['State']['Running']:raise RuntimeError('Events runtime exited: '+call(['docker','logs',app])[-1500:])
                time.sleep(.5)
            else:raise RuntimeError('Events runtime did not become healthy')
            verify_tmp = (
                "import os, stat; info = os.stat('/tmp'); "
                "assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (65532, 65532, 0o700)"
            )
            call(['docker','exec',app,'/app/.venv/bin/python','-c',verify_tmp])
            tid, eid = uuid.uuid4(), uuid.uuid4()
            body={'event_id':str(eid),'envelope':{'event_type':'payment.obligation.recorded.v1','service':'payment-service',
                'tenant_id':str(tid),'occurred_at':datetime.now(timezone.utc).isoformat(),'payload':{'tenant_id':str(tid),'lease_id':str(uuid.uuid4()),
                'billing_record_id':str(uuid.uuid4()),'source_event_id':str(uuid.uuid4()),'net_usdc_atoms':10}}}
            request=json.dumps(body)
            delivery="import json,urllib.request; body="+repr(request)+"; request=urllib.request.Request('http://127.0.0.1:8000/events',data=body.encode(),headers={'Authorization':'Bearer disposable-producer','Idempotency-Key':"+repr(str(eid))+",'Content-Type':'application/json'}); print(urllib.request.urlopen(request).read().decode())"
            first=json.loads(call(['docker','exec',app,'/app/.venv/bin/python','-c',delivery]))
            second=json.loads(call(['docker','exec',app,'/app/.venv/bin/python','-c',delivery]))
            if first['duplicate'] or not second['duplicate'] or sql('SELECT count(*) FROM public.controlplane_events') != '1':
                raise ValueError('Real HTTP compatibility append must commit exactly once')
            receipt=json.loads(call(['docker','exec',app,'cat','/opt/events-owner/runtime-receipt.json']))
            if receipt['service_wheel']!=args.wheel.name or receipt['wheel_sha256'][args.wheel.name]!=hashlib.sha256(args.wheel.read_bytes()).hexdigest():
                raise ValueError('Runtime wheel differs from tested artifact')
            source=Path(__file__).resolve().parents[1]
            for target,relative in {'selfhost/entrypoint.py':'selfhost/entrypoint.py',
                'owner-migrations/migrate.py':'src/controlplane_events/migrate.py',
                'owner-migrations/migrations/0001.sql':'src/controlplane_events/migrations/0001.sql'}.items():
                if receipt['source_resource_sha256'][target]!=hashlib.sha256((source/relative).read_bytes()).hexdigest():
                    raise ValueError('Runtime resource differs from qualified source')
            if image['Config']['User']!='65532:65532':raise ValueError('Runtime must use its non-root account')
            if not args.prototype:
                if not receipt['source_clean'] or image['Config']['Labels']['org.opencontainers.image.revision']!=receipt['source_sha']:
                    raise ValueError('Runtime source identity differs')
            call(['docker','rm','-f',app])
            def probe_guard(name, database_url, *, expect_refusal=True):
                private = envfile(name+'.env', {
                    'DATABASE_URL': database_url, 'EVENTS_LEGACY_LOG_FORWARD': '1',
                })
                check_owner_guard(image_id, network, private, expect_refusal=expect_refusal)

            probe_guard('valid-owner', url, expect_refusal=False)
            # A valid owner receipt must not authorize superuser or public-schema use.
            probe_guard('privileged-role','postgresql+psycopg://postgres:'+password+'@database:5432/postgres?'+urlencode({'options':'-c search_path=events_owned,public'}))
            probe_guard('public-schema',url+'?'+urlencode({'options':'-c search_path=public'}))
            # Corrupted receipts cannot be accepted as a healthy runtime.
            sql("UPDATE events_owned.owner_schema_version SET sha256='corrupted-fixture';")
            probe_guard('corrupted-receipt',url)
            sql('DROP TABLE events_owned.owner_schema_version;')
            probe_guard('missing-owner-receipt',url)
            print(json.dumps({'owner_migrations_idempotent':True,'default_entrypoint_healthy':True,'corrupt_receipt_refused':True,
                'nonprivileged_owner_role':True,'network':'internal-only','provider_egress':False,'prototype':args.prototype,'source_sha':receipt['source_sha']}))
        finally:
            for name in (app,postgres):subprocess.run(['docker','rm','-f',name],capture_output=True)
            if created_network:subprocess.run(['docker','network','rm',network],capture_output=True)


if __name__=='__main__':main()
