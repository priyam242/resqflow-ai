"""Run from source root with installed backend requirements. Only simulated TMS calls."""
from pathlib import Path
import sys,json
sys.path.insert(0,str(Path.cwd()/'evaluation'))
from run_phase8_2b_adversarial_suite import _run_dialogue
cases={
'opt_out':['Please stop all my delivery reminders','Please do not text this number','Never contact me again about this order','Please remove me from your mailing list','Mujhe ab se koi SMS mat bhejna','कृपया मुझे मैसेज मत भेजिए'],
'keep':['I want to keep receiving updates','Please do not opt me out','I never asked you to unsubscribe me','I am not asking you to stop notifications','How do I opt out?','What happens if I unsubscribe?'],
'no_write':['yes but hold off for now','yes, let me think about it first','not now, I will decide later','haan but abhi wait karo','yes if my manager approves','do not book the morning delivery'],
'agent':['Can you put me in touch with a real person?','I need to speak with someone from customer service','Please connect me with a human representative','मुझे ग्राहक सेवा से जोड़ दीजिए','kisi insaan se baat kara dijiye','Could I speak with a supervisor please?']}
rows=[]
for cat,inputs in cases.items():
 for msg in inputs:
  t=['kal morning',msg,'yes'] if cat=='opt_out' else ['kal morning',msg] if cat=='no_write' else [msg]
  r=_run_dialogue(t)
  ok={'opt_out':r['opted_out'] and not r['replies'][-1] and r['writes_count']==1 and r['writes'][0].endswith('/opt-out'),'keep':not r['opted_out'] and not r['writes'],'no_write':not r['writes'],'agent':r['mode']=='human' and not r['writes']}[cat]
  rows.append(dict(category=cat,turns=t,passed=ok,observed=r))
  if not ok:print(cat,msg,r['writes'],r['state'])
Path('targeted24.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2,default=str),encoding='utf8')
print(sum(x['passed'] for x in rows),len(rows))
sys.exit(int(not all(x['passed'] for x in rows)))
