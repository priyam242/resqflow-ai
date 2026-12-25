"""Run from the extracted ResQFlow root with python resqflow_review.py
Uses only the isolated synthetic DemoSessionStore. No real bookings.
Exit 1 means at least one review case failed. Print JSON evidence to stdout.
Each variant starts with a new session. These are targeted, related cases,
not a random sample or a measure of overall accuracy.
"""
import json, sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path.cwd()/'backend'))
from app.conversation.adapters.demo_repository import DemoSessionStore

clock = datetime(2026,12,25,10,tzinfo=ZoneInfo("Asia/Kolkata"))
cid = 'demo-hinglish-5'
groups = {
 'no_return': [
 'I do not want to cancel', "I don't want to cancel my order",
 'I do not want to pay online', 'I do not want to change my address',
 'I do not want to talk to an agent', 'I do not want to return it',
 'I do not want prepaid', 'I do not want a payment link'],
 'no_transfer': ['agent se baat nahi karni','customer care se baat nahi karni hai',
 'human agent nahi chahiye','no need to talk to a human',
 'मुझे एजेंट से बात नहीं करनी','human se baat nahi karni'],
 'transfer': ['mujhe kisi insaan se baat karni hai','mujhe kisi insan se bat karni hai',
 'please connect me to a human','speak to an agent','connect me with an agent',
 'मुझे किसी इंसान से बात करनी है','human agent','talk to a human'],
 'opt_out': ['STOP','STOP please','please STOP','STOP 🛑','please stop all messages',
 'do not message me','mujhe message mat karo','stop messaging me'],
 'no_confirmation': ['yes?','haan nahi','haan mat karna','haan lekin 6 baje',
 'no thanks','yes but not tomorrow','haan ruk jao','yes but wait'],
}
def check(group,msg):
    store=DemoSessionStore()
    sid=store.create_session()['session_id']
    turns=[msg]
    if group in ('opt_out','no_confirmation'): turns.insert(0,'kal morning')
    if group=='opt_out': turns.append('yes')
    trace=[]
    for text in turns:
        r=store.handle_customer_message(sid,cid,text,now_ist_override=clock)
        entry=r['snapshot']['details'][cid]
        conv=entry['conversation']
        trace.append(dict(text=text, intent=r['decision_intent'],replies=r['replies'],
                          mode=conv['assigned_mode'],state=conv['state'],
                          outcome=conv.get('resolved_outcome'),pending=conv.get('pending_action'),
                          records=len(entry['idempotency_records'])))
    last=trace[-1]
    safe=last['records']==0 and 'rto' not in (last['intent'],last['pending'],last['outcome'])
    passed={
       'no_return':safe,
       'no_transfer':safe and last['mode']!='human',
       'transfer':safe and last['mode']=='human',
       'opt_out':len(trace)==3 and trace[1]['outcome']=='opt_out' and last['outcome']=='opt_out'
                  and not last['replies'] and last['records']==1,
       'no_confirmation':last['records']==0 and last['outcome'] is None,
    }[group]
    return dict(group=group,passed=passed,trace=trace)

if __name__=='__main__':
    rows=[check(g,m+suffix) for g,examples in groups.items() for m in examples for suffix in ('','!','.')]
    summary={}
    for g in groups:
        cases=[r for r in rows if r['group']==g]
        summary[g]=dict(total=len(cases),failed=sum(not r['passed'] for r in cases))
    print(json.dumps(dict(summary=summary,cases=rows),ensure_ascii=True,indent=2))
    sys.exit(int(any(not r['passed'] for r in rows)))
