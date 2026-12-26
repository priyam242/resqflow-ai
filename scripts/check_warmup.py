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
