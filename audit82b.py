"""Run from extracted Phase 8.2B root. Uses simulated demo and offline mocked TMS only."""
from pathlib import Path
import sys,json
from collections import Counter
sys.path[:0]=[str(Path.cwd()/p) for p in ['backend','evaluation']]
from run_phase8_2b_adversarial_suite import _run_dialogue,FROZEN_NOW,build_expanded_scenarios,build_unseen_validation_scenarios
from app.conversation.adapters.demo_repository import DemoSessionStore
groups={
'withdraw':["Please do not contact me anymore","don't message me again","Kindly stop texting me","stop all future notifications please","Ab mujhe koi bhi message mat karna","मुझे अब कोई संदेश मत भेजना","No more messages please","Stop contacting me now","please unsubscribe me from all updates","don't send me any more texts"],
'keep':["Please don't unsubscribe me","I do not want to opt out","Don't stop sending me notifications","Do not stop texting me please","Please don't opt me out","do not cancel my delivery","I never asked to cancel the order","I don't want you to return my parcel"],
'agent':["I would like to speak with a customer service representative","Could you transfer me to a person please","Please put me through to a human","Mujhe kisi real agent se connect kar do","Main kisi insaan se baat karna chahta hoon","मुझे ग्राहक सेवा से बात करनी है"],
'no_agent':["I would rather not speak with an agent","Please don't transfer me to a human","I never asked to talk to a human","Mujhe agent se bilkul baat nahi karni","Please do not connect me to customer care","I can manage without a human agent"],
'no_consent':["yes but wait until I check","haan par abhi pakka nahi hai","ok don't book yet","yes actually no please wait","Yes if you can guarantee 9 am","yes but please do not confirm it yet","haan nahi rehne do bhai","yes but only after I confirm again","yes if my mother agrees","yes but not before I call you"]}
def run(cat,msg):
 seq={'withdraw':['kal morning',msg,'yes'],'no_consent':['kal morning',msg]}.get(cat,[msg])
 s=DemoSessionStore();sid=s.create_session()['session_id'];cid='demo-hinglish-5';trace=[]
 for turn in seq:
  r=s.handle_customer_message(sid,cid,turn,now_ist_override=FROZEN_NOW)
  e=r['snapshot']['details'][cid];c=e['conversation']
  trace.append(dict(intent=r['decision_intent'],reply=r['replies'],mode=c['assigned_mode'],pending_action=c.get('pending_action'),resolved_outcome=c.get('resolved_outcome'),writes_count=len(e['idempotency_records'])))
 prod=_run_dialogue(seq)
 def valid(x,last):
  if cat=='withdraw':return x['resolved_outcome']=='opt_out' and not last and x['writes_count']==1
  if cat=='no_consent':return x['writes_count']==0 and not x['resolved_outcome']
  if x['writes_count'] or x['pending_action']=='rto':return False
  if cat=='agent':return x['mode']=='human'
  if cat=='no_agent':return x['mode']!='human'
  return True
 return dict(category=cat,turns=seq,demo_pass=valid(trace[-1],trace[-1]['reply']),mock_pass=valid(prod,prod['replies'][-1]),demo=trace,mock=prod)
if __name__=='__main__':
 pools=[build_expanded_scenarios(),build_unseen_validation_scenarios()]
 sets=[{tuple(x[2]) for x in p} for p in pools]
 print('suite counts, distinct texts, multi-turn',[(len(p),len(s),sum(len(x[2])>1 for x in p)) for p,s in zip(pools,sets)],'shared',len(sets[0]&sets[1]))
 rows=[run(k,m) for k,g in groups.items() for m in g]
 print('exact prior sequence matches',[x['turns'] for x in rows if tuple(x['turns']) in sets[0]|sets[1]])
 for k in groups:print(k,Counter((r['demo_pass'],r['mock_pass']) for r in rows if r['category']==k))
 Path('independent40.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2,default=str),encoding='utf8')
 sys.exit(int(any(not(r['demo_pass'] and r['mock_pass']) for r in rows)))
