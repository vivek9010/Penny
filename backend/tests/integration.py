"""Run inside API container. Creates and removes an isolated PostgreSQL database."""
import http.cookiejar
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request
import urllib.error
import uuid
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

name='penny_test_'+uuid.uuid4().hex[:12]
url=make_url(os.environ['DATABASE_URL'])
admin=create_engine(url,isolation_level='AUTOCOMMIT')
with admin.connect() as c: c.execute(text('CREATE DATABASE '+name))
env={**os.environ,'DATABASE_URL':url.set(database=name).render_as_string(hide_password=False)}
server=None
checks=0
class Client:
    def __init__(self): self.jar=http.cookiejar.CookieJar(); self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
    def call(self,path,method='GET',data=None,expected=200,headers=None):
        global checks
        req=urllib.request.Request('http://127.0.0.1:8001/api'+path,data=json.dumps(data).encode() if data is not None else None,method=method,headers=headers or {'Content-Type':'application/json','X-Penny-Request':'1'})
        try:
            with self.opener.open(req,timeout=40) as response: status=response.status; raw=response.read()
        except urllib.error.HTTPError as e: status=e.code; raw=e.read()
        assert status==expected, f'{method} {path}: expected {expected}, got {status}: {raw[:300]}'
        checks+=1
        try: return json.loads(raw)
        except json.JSONDecodeError:return raw.decode()
try:
    subprocess.run([sys.executable,'-m','alembic','upgrade','head'],env=env,check=True,stdout=subprocess.DEVNULL)
    server=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--port','8001'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    a=Client(); b=Client(); anon=Client()
    for _ in range(50):
        try: a.call('/health'); break
        except urllib.error.URLError: time.sleep(.2)
    anon.call('/workspaces',expected=401)
    a.call('/auth/register','POST',{'email':'owner@example.com','password':'SyntheticPassword123!','currency':'INR'},201)
    a.call('/auth/register','POST',{'email':'owner@example.com','password':'SyntheticPassword123!'},409)
    b.call('/auth/register','POST',{'email':'viewer@example.com','password':'SyntheticPassword123!'},201)
    w=a.call('/workspaces')[0]['id']; other=b.call('/workspaces')[0]['id']
    cats=a.call(f'/workspaces/{w}/categories'); cid=cats[0]['id']
    b.call(f'/workspaces/{w}/categories',expected=404)
    tx={'date':'2026-10-15','amount':'100.10','currency':'INR','merchant':'Synthetic cafe','description':'Lunch','kind':'expense','category_id':cid,'remember':True}
    t=a.call(f'/workspaces/{w}/transactions','POST',tx,201)
    b.call(f'/workspaces/{w}/transactions/{t["id"]}','PUT',tx,404)
    alien=b.call(f'/workspaces/{other}/categories')[0]['id']
    a.call(f'/workspaces/{w}/transactions','POST',{**tx,'category_id':alien},422)
    a.call(f'/workspaces/{w}/transactions','POST',{**tx,'amount':'-2'},422)
    a.call(f'/workspaces/{w}/transactions','POST',{**tx,'amount':'1.001'},422)
    a.call(f'/workspaces/{w}/transactions','POST',{**tx,'kind':'refund','amount':'10.00'},201)
    a.call(f'/workspaces/{w}/transactions','POST',{**tx,'kind':'transfer','amount':'999'},201)
    a.call(f'/workspaces/{w}/transactions','POST',{**tx,'kind':'income','amount':'500'},201)
    a.call(f'/workspaces/{w}/transactions','POST',{**tx,'currency':'USD','amount':'9000'},201)
    summary=a.call(f'/workspaces/{w}/summary?month=2026-10&currency=INR')
    assert summary['net_spent']=='90.10' and summary['balance']=='409.90',summary
    a.call(f'/workspaces/{w}/budgets','PUT',{'category_id':cid,'month':'2026-10','currency':'INR','amount':'200'})
    assert a.call(f'/workspaces/{w}/summary?month=2026-10&currency=INR')['budgets'][0]['spent']=='90.10'
    # Recurring schedules create ledger entries only when explicitly requested.
    recurring={'merchant':'Synthetic monthly plan','description':'Fixed monthly test','amount':'25.00','currency':'INR','kind':'expense','category_id':cid,'cadence':'monthly','next_due':'2024-01-31','end_date':'2024-04-30'}
    schedule=a.call(f'/workspaces/{w}/recurrences','POST',recurring,201)
    assert schedule['active'] and schedule['next_due']=='2024-01-31'
    generated=a.call(f'/workspaces/{w}/recurrences/generate','POST',{})
    assert generated=={'generated':4,'still_due':0},generated
    assert a.call(f'/workspaces/{w}/recurrences/generate','POST',{})['generated']==0
    feb=a.call(f'/workspaces/{w}/transactions?month=2024-02&currency=INR')
    assert any(t['merchant']=='Synthetic monthly plan' and t['date']=='2024-02-29' for t in feb['items']),feb
    assert not next(r for r in a.call(f'/workspaces/{w}/recurrences') if r['id']==schedule['id'])['active']
    a.call(f'/workspaces/{w}/recurrences/{schedule["id"]}','PATCH',{'active':True},409)
    # The receipt endpoint validates payloads before making any provider call.
    malformed_image=base64.b64encode(b'not an image'*4).decode()
    a.call(f'/workspaces/{w}/receipts/extract','POST',{'mime_type':'image/png','image_base64':malformed_image},422)
    b.call(f'/workspaces/{w}/receipts/extract','POST',{'mime_type':'image/png','image_base64':malformed_image},404)
    rule=a.call(f'/workspaces/{w}/categorize','POST',{'merchant':'Synthetic cafe','description':'Lunch'})
    assert rule['source']=='rule'
    # Actual Groq inference uses synthetic data only.
    ai=a.call(f'/workspaces/{w}/categorize','POST',{'merchant':'City bus','description':'Bus ticket for commute'})
    assert ai['category']=='Transport' and ai['category_id'],ai
    print('Live Groq structured classification passed.')
    csvdata={'content':'date,merchant,amount\n2026-10-17,Synthetic import,12.34\n','currency':'INR'}
    assert len(a.call(f'/workspaces/{w}/import/preview','POST',csvdata)['rows'])==1
    assert a.call(f'/workspaces/{w}/import/commit','POST',csvdata)['imported']==1
    assert a.call(f'/workspaces/{w}/import/commit','POST',csvdata)['skipped']==1
    invalid={'content':'date,merchant,amount\n2026-10-17,Bad,not-money\n'}
    assert a.call(f'/workspaces/{w}/import/preview','POST',invalid)['errors']
    a.call(f'/workspaces/{w}/import/commit','POST',invalid,422)
    export=a.call(f'/workspaces/{w}/export?month=2026-10&currency=INR');assert 'Synthetic import' in export
    token=a.call(f'/workspaces/{w}/invitations','POST',{'email':'viewer@example.com','role':'viewer'})['token']
    cancelled=a.call(f'/workspaces/{w}/invitations','POST',{'email':'cancel@example.com','role':'member'})['token']
    pending=a.call(f'/workspaces/{w}/invitations')
    cancelled_id=next(i['id'] for i in pending if i['email']=='cancel@example.com')
    a.call(f'/workspaces/{w}/invitations/{cancelled_id}','DELETE')
    assert all(i['email']!='cancel@example.com' for i in a.call(f'/workspaces/{w}/invitations'))
    a.call(f'/workspaces/{w}/invitations/{cancelled_id}','DELETE',expected=404)
    b.call('/invitations/accept','POST',{'token':token})
    b.call(f'/workspaces/{w}/summary?month=2026-10&currency=INR')
    b.call(f'/workspaces/{w}/recurrences','POST',{**recurring,'merchant':'Viewer schedule'},403)
    b.call(f'/workspaces/{w}/receipts/extract','POST',{'mime_type':'image/png','image_base64':malformed_image},403)
    b.call(f'/workspaces/{w}/transactions','POST',tx,403)
    b.call('/invitations/accept','POST',{'token':token},400)
    people=a.call(f'/workspaces/{w}/members')
    owner_membership=next(m['id'] for m in people if m['role']=='owner')
    viewer_membership=next(m['id'] for m in people if m['role']=='viewer')
    a.call(f'/workspaces/{w}/members/{owner_membership}','DELETE',expected=409)
    a.call(f'/workspaces/{w}/members/{viewer_membership}','DELETE')
    b.call(f'/workspaces/{w}/summary?month=2026-10&currency=INR',expected=404)
    a.call(f'/workspaces/{w}/transactions/{t["id"]}','PUT',{**tx,'amount':'55.55'})
    a.call(f'/workspaces/{w}/transactions/{t["id"]}','DELETE')
    a.call('/auth/logout','POST',{})
    a.call('/auth/me',expected=401)
    a.call('/auth/login','POST',{'email':'owner@example.com','password':'wrongpassword'},401)
    a.call('/auth/login','POST',{'email':'owner@example.com','password':'SyntheticPassword123!'})
    a.call('/auth/logout','POST',{},403,headers={'Content-Type':'application/json','X-Penny-Request':'1','Origin':'https://evil.example'})
    print(f'PASS: {checks} HTTP checks plus exact totals, isolation, permissions, CSV idempotency, sessions and AI assertions.')
finally:
    if server: server.terminate(); server.wait(timeout=10)
    with admin.connect() as c: c.execute(text('DROP DATABASE '+name+' WITH (FORCE)'))
    admin.dispose()
    print('Isolated test database removed; user database untouched.')
