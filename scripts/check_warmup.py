import yaml, subprocess
src=yaml.safe_load(open('.github/workflows/maintenance_cron.yml'))
step=next(s['run'] for s in src['jobs']['trigger-maintenance']['steps'] if 'WARMUP_BUDGET_S=' in s.get('run',''))
for up,ready in [(0,200),(180,200),(240,200),(0,503),(999,200)]:
 setup="""set -e
RESQFLOW_APP_URL=http://fake.invalid
clock=0
date(){ echo "$clock"; }
sleep(){ clock=$((clock + $1)); }
curl(){ if [[ "$*" == *api/ready* ]]; then echo "$ready 0.00"; elif ((clock >= up)); then echo "200 0.00"; else echo "502 0.00"; fi; }
trap 'echo elapsed=$clock' EXIT
"""
 r=subprocess.run(['bash','-c',f'up={up}; ready={ready}\n'+setup+step],timeout=5,capture_output=True,text=True)
 print(up,ready,r.returncode,r.stdout.splitlines()[-3:],r.stderr)
 if r.returncode != (0 if up < 360 and ready == 200 else 1):
  raise SystemExit("Unexpected warmup outcome")

# Exercise the actual preflight in both runner modes with a virtual clock.
jobs = src['jobs']
assert jobs['recover-maintenance']['steps'] == jobs['trigger-maintenance']['steps']
assert jobs['recover-maintenance']['env']['ALLOW_RECOVERY'] == 'false'
assert jobs['recover-maintenance']['if'] == "needs.trigger-maintenance.outputs.retry == 'true'"
post = next(s for s in jobs['trigger-maintenance']['steps'] if s.get('id') == 'tick')
assert post['if'] == "steps.warmup.outputs.retry != 'true'"
assert post['run'].count('-X POST') == 1 and '--retry' not in post['run']
for recovery, up, ready, expected, defer in [
    ('true', 999, 200, 0, True), ('false', 999, 200, 1, False),
    ('false', 0, 200, 0, False), ('true', 0, 503, 0, True),
    ('true', 0, 401, 1, False), ('true', 0, 200, 0, False),
]:
    config = f'ALLOW_RECOVERY={recovery}; GITHUB_OUTPUT=/dev/stdout; up={up}; ready={ready}\n'
    result = subprocess.run(['bash', '-c', config + setup + step], timeout=5, capture_output=True, text=True)
    assert result.returncode == expected, result.stdout
    assert ('retry=true' in result.stdout) == defer, result.stdout
    print('PASS preflight', recovery, up, ready, 'deferred', defer)

    if recovery == "true" and up == 999:
        assert "Repeated HTTP 502" in result.stdout
        assert 120 <= int(result.stdout.split("elapsed=")[-1]) < 360
