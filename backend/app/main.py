import csv
import hashlib
import io
import os
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import FastAPI, Depends, HTTPException, Request, Response, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import select, func, text, or_
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from .database import engine
from .models import User, Workspace, WorkspaceMembership, WorkspaceInvitation, Category, Transaction, Budget, MerchantRule, LoginSession
from .ai import classify

app = FastAPI(title='Penny Expense Tracker', version='1.0.0')
ph = PasswordHasher()
DUMMY_HASH = ph.hash(secrets.token_urlsafe(24))
DEFAULT_CATEGORIES = ['Food & dining','Groceries','Transport','Housing','Utilities','Shopping','Health','Entertainment','Education','Travel','Salary','Other']
CURRENCIES = ['INR','USD','EUR','GBP']
BUCKETS = defaultdict(deque)
LOCK = threading.Lock()
AI_LOCK = threading.Lock()

def throttle(key, limit, seconds=60):
    with LOCK:
        now=time.monotonic()
        q=BUCKETS[key]
        while q and q[0] < now-seconds: q.popleft()
        if len(q)>=limit: raise HTTPException(429,'Too many requests. Please wait and retry.')
        q.append(now)
        if len(BUCKETS)>10000:
            for k in list(BUCKETS):
                if not BUCKETS[k] or BUCKETS[k][-1]<now-86400: BUCKETS.pop(k,None)

@app.middleware('http')
async def protect(request: Request, call_next):
    if request.method not in ('GET','HEAD','OPTIONS'):
        allowed=os.getenv('ALLOWED_ORIGINS','http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:8080,http://localhost:8080').split(',')
        origin=request.headers.get('origin')
        if origin and origin not in allowed: return JSONResponse({'detail':'Origin not allowed'},status_code=403)
        if request.headers.get('x-penny-request') != '1': return JSONResponse({'detail':'Missing request protection header'},status_code=403)
        body=await request.body()
        if len(body)>2_000_000: return JSONResponse({'detail':'Request too large (2 MB maximum)'},status_code=413)
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Cache-Control']='no-store'
    return response

@app.exception_handler(IntegrityError)
async def conflict(request, exc): return JSONResponse({'detail':'This record conflicts with an existing record. Refresh and try again.'},status_code=409)

@app.exception_handler(SQLAlchemyError)
async def db_error(request, exc): return JSONResponse({'detail':'Database operation failed. Please try again.'},status_code=503)

def db():
    if engine is None: raise HTTPException(503,'Database not configured')
    with Session(engine) as session:
        yield session

def secret():
    value=os.getenv('JWT_SECRET','')
    if len(value)<32: raise HTTPException(503,'JWT_SECRET must contain at least 32 characters')
    return value

def user(request: Request, s: Session=Depends(db)):
    try:
        claims=jwt.decode(request.cookies.get('penny_session',''),secret(),algorithms=['HS256'],audience='penny',options={'require':['exp','sub','jti','aud']})
        login=s.get(LoginSession,uuid.UUID(claims['jti']))
        if not login or login.user_id!=uuid.UUID(claims['sub']) or login.expires_at<=datetime.now(timezone.utc): raise ValueError()
        person=s.get(User,login.user_id)
        if not person: raise ValueError()
        return person
    except (jwt.PyJWTError,ValueError,KeyError): raise HTTPException(401,'Please sign in') from None

def access(s, person, wid, write=False, admin=False):
    membership=s.scalar(select(WorkspaceMembership).where(WorkspaceMembership.workspace_id==wid,WorkspaceMembership.user_id==person.id))
    if not membership: raise HTTPException(404,'Workspace not found')
    if write and membership.role=='viewer': raise HTTPException(403,'This workspace is read-only for you')
    if admin and membership.role not in ('owner','admin'): raise HTTPException(403,'Administrator access required')
    return membership

def category_check(s,wid,cid):
    if cid and not s.scalar(select(Category.id).where(Category.id==cid,Category.workspace_id==wid)): raise HTTPException(422,'Category does not belong to this workspace')

def login_cookie(s, person, response):
    expiry=datetime.now(timezone.utc)+timedelta(hours=12)
    login=LoginSession(user_id=person.id,expires_at=expiry)
    s.add(login); s.flush()
    token=jwt.encode({'sub':str(person.id),'jti':str(login.id),'exp':expiry,'aud':'penny'},secret(),algorithm='HS256')
    response.set_cookie('penny_session',token,httponly=True,secure=os.getenv('COOKIE_SECURE','false')=='true',samesite='strict',max_age=43200,path='/api')

def person_json(p): return {'id':str(p.id),'email':p.email,'currency':p.currency}

def seed_workspace(s,person,name,kind='personal'):
    w=Workspace(name=name,workspace_type=kind,created_by_user_id=person.id)
    s.add(w); s.flush()
    s.add(WorkspaceMembership(workspace_id=w.id,user_id=person.id,role='owner'))
    for name in DEFAULT_CATEGORIES: s.add(Category(workspace_id=w.id,created_by_user_id=person.id,name=name))
    return w

class Input(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)

class Credentials(Input):
    email: EmailStr
    password: str=Field(min_length=10,max_length=128)
    @field_validator('email')
    @classmethod
    def normalize(cls,v): return v.lower()

class Register(Credentials):
    currency: Literal['INR','USD','EUR','GBP']='INR'

@app.get('/api/health')
def health():
    status='not_configured'
    if engine:
        try:
            with engine.connect() as c: c.execute(text('SELECT 1'))
            status='connected'
        except SQLAlchemyError: status='unavailable'
    return {'status':'ok','database':status,'version':'1.0.0'}

@app.post('/api/auth/register',status_code=201)
def register(data:Register,request:Request,response:Response,s:Session=Depends(db)):
    throttle(('auth',request.client.host),10,60)
    if s.scalar(select(User.id).where(func.lower(User.email)==data.email)): raise HTTPException(409,'An account with this email already exists')
    p=User(email=data.email,password_hash=ph.hash(data.password),currency=data.currency)
    s.add(p); s.flush(); seed_workspace(s,p,'Personal workspace'); login_cookie(s,p,response); s.commit()
    return person_json(p)

@app.post('/api/auth/login')
def login(data:Credentials,request:Request,response:Response,s:Session=Depends(db)):
    throttle(('auth',request.client.host),10,60)
    p=s.scalar(select(User).where(func.lower(User.email)==data.email))
    try: ph.verify(p.password_hash if p else DUMMY_HASH,data.password)
    except (VerificationError,InvalidHashError): raise HTTPException(401,'Invalid email or password') from None
    if not p: raise HTTPException(401,'Invalid email or password')
    login_cookie(s,p,response); s.commit(); return person_json(p)

@app.get('/api/auth/me')
def me(p:User=Depends(user)): return person_json(p)

@app.post('/api/auth/logout')
def logout(request:Request,response:Response,s:Session=Depends(db),p:User=Depends(user)):
    claims=jwt.decode(request.cookies['penny_session'],secret(),algorithms=['HS256'],audience='penny')
    entry=s.get(LoginSession,uuid.UUID(claims['jti']))
    if entry: s.delete(entry)
    s.commit(); response.delete_cookie('penny_session',path='/api'); return {'ok':True}

@app.get('/api/workspaces')
def workspaces(s:Session=Depends(db),p:User=Depends(user)):
    rows=s.execute(select(Workspace,WorkspaceMembership.role).join(WorkspaceMembership,Workspace.id==WorkspaceMembership.workspace_id).where(WorkspaceMembership.user_id==p.id).order_by(Workspace.created_at)).all()
    return [{'id':str(w.id),'name':w.name,'type':w.workspace_type,'role':r} for w,r in rows]

class WorkspaceInput(Input):
    name:str=Field(min_length=1,max_length=120)
    type:Literal['personal','household','business']='household'

@app.post('/api/workspaces',status_code=201)
def workspace_create(data:WorkspaceInput,s:Session=Depends(db),p:User=Depends(user)):
    w=seed_workspace(s,p,data.name,data.type); s.commit(); return {'id':str(w.id)}

@app.get('/api/workspaces/{wid}/categories')
def categories(wid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    return [{'id':str(c.id),'name':c.name} for c in s.scalars(select(Category).where(Category.workspace_id==wid).order_by(Category.name))]

class NameInput(Input): name:str=Field(min_length=1,max_length=80)

@app.post('/api/workspaces/{wid}/categories',status_code=201)
def category_create(wid:uuid.UUID,data:NameInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True)
    c=Category(workspace_id=wid,created_by_user_id=p.id,name=data.name); s.add(c); s.commit(); return {'id':str(c.id),'name':c.name}

class TransactionInput(Input):
    date:date
    amount:Decimal=Field(gt=0,max_digits=14,decimal_places=2)
    currency:Literal['INR','USD','EUR','GBP']='INR'
    merchant:str=Field(min_length=1,max_length=200)
    description:str=Field(default='',max_length=1000)
    kind:Literal['expense','income','transfer','refund']='expense'
    category_id:uuid.UUID|None=None
    remember:bool=False
    category_source:Literal["manual","ai"]="manual"

def tx_json(t):
    return {k:str(getattr(t,k)) if getattr(t,k) is not None else None for k in ['id','date','amount','currency','merchant','description','kind','category_id','category_source']}

def assign(s,wid,data):
    category_check(s,wid,data.category_id)
    values=data.model_dump(exclude={'remember','category_source'})
    source=data.category_source if data.category_id else 'uncategorized'
    if not data.category_id:
        rule=s.scalar(select(MerchantRule).where(MerchantRule.workspace_id==wid,MerchantRule.merchant==data.merchant.casefold()))
        if rule: values['category_id']=rule.category_id; source='rule'
    if data.remember and data.category_id:
        rule=s.scalar(select(MerchantRule).where(MerchantRule.workspace_id==wid,MerchantRule.merchant==data.merchant.casefold()))
        if rule: rule.category_id=data.category_id
        else: s.add(MerchantRule(workspace_id=wid,merchant=data.merchant.casefold(),category_id=data.category_id))
    return {**values,'category_source':source}

@app.post('/api/workspaces/{wid}/transactions',status_code=201)
def create_transaction(wid:uuid.UUID,data:TransactionInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True)
    t=Transaction(workspace_id=wid,created_by_user_id=p.id,**assign(s,wid,data)); s.add(t); s.commit(); return tx_json(t)

def owned_tx(s,wid,tid):
    t=s.scalar(select(Transaction).where(Transaction.workspace_id==wid,Transaction.id==tid))
    if not t: raise HTTPException(404,'Transaction not found')
    return t

@app.put('/api/workspaces/{wid}/transactions/{tid}')
def update_transaction(wid:uuid.UUID,tid:uuid.UUID,data:TransactionInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); t=owned_tx(s,wid,tid)
    for k,v in assign(s,wid,data).items(): setattr(t,k,v)
    s.commit(); return tx_json(t)

@app.delete('/api/workspaces/{wid}/transactions/{tid}')
def delete_transaction(wid:uuid.UUID,tid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); s.delete(owned_tx(s,wid,tid)); s.commit(); return {'ok':True}

def filtered(wid,month,currency,search='',category=None):
    statement=select(Transaction).where(Transaction.workspace_id==wid,Transaction.currency==currency)
    try:
        start=date.fromisoformat(month+'-01'); end=(start.replace(day=28)+timedelta(days=4)).replace(day=1)
    except ValueError: raise HTTPException(422,'Invalid month') from None
    statement=statement.where(Transaction.date>=start,Transaction.date<end)
    if search: statement=statement.where(or_(Transaction.merchant.ilike('%'+search+'%'),Transaction.description.ilike('%'+search+'%')))
    if category=='uncategorized': statement=statement.where(Transaction.category_id.is_(None))
    elif category:
        try: statement=statement.where(Transaction.category_id==uuid.UUID(category))
        except ValueError: raise HTTPException(422,'Invalid category') from None
    return statement

@app.get('/api/workspaces/{wid}/transactions')
def transactions(wid:uuid.UUID,month:str,currency:Literal['INR','USD','EUR','GBP']='INR',search:str=Query('',max_length=200),category:str|None=None,page:int=Query(1,ge=1),s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid); q=filtered(wid,month,currency,search,category)
    count=s.scalar(select(func.count()).select_from(q.subquery()))
    rows=s.scalars(q.order_by(Transaction.date.desc(),Transaction.created_at.desc(),Transaction.id).offset((page-1)*25).limit(25))
    return {'items':[tx_json(t) for t in rows],'total':count,'page':page}

@app.get('/api/workspaces/{wid}/summary')
def summary(wid:uuid.UUID,month:str,currency:Literal['INR','USD','EUR','GBP']='INR',s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid); q=filtered(wid,month,currency)
    totals=defaultdict(Decimal); bycat=defaultdict(Decimal); days=defaultdict(Decimal); count=0
    for t in s.scalars(q):
        count+=1; totals[t.kind]+=t.amount
        if t.kind in ('expense','refund'):
            amount=t.amount if t.kind=='expense' else -t.amount
            bycat[str(t.category_id) if t.category_id else 'uncategorized']+=amount
            days[t.date.isoformat()]+=amount
    names={str(c.id):c.name for c in s.scalars(select(Category).where(Category.workspace_id==wid))}
    net=totals['expense']-totals['refund']
    budgets=list(s.scalars(select(Budget).where(Budget.workspace_id==wid,Budget.month==month,Budget.currency==currency)))
    return {'expense':str(totals['expense']),'refund':str(totals['refund']),'net_spent':str(net),'income':str(totals['income']),'balance':str(totals['income']-net),'count':count,'budget':str(sum((b.amount for b in budgets),Decimal(0))),'categories':[{'id':cid,'name':names.get(cid,'Uncategorized'),'amount':str(amount)} for cid,amount in sorted(bycat.items(),key=lambda x:x[1],reverse=True)],'daily':[{'date':day,'amount':str(amount)} for day,amount in sorted(days.items())],'budgets':[{'id':str(b.id),'category_id':str(b.category_id),'name':names.get(str(b.category_id),'Category'),'amount':str(b.amount),'spent':str(bycat[str(b.category_id)])} for b in budgets]}

class BudgetInput(Input):
    category_id:uuid.UUID
    month:str=Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    currency:Literal['INR','USD','EUR','GBP']='INR'
    amount:Decimal=Field(gt=0,max_digits=14,decimal_places=2)

@app.put('/api/workspaces/{wid}/budgets')
def budget_save(wid:uuid.UUID,data:BudgetInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); category_check(s,wid,data.category_id)
    b=s.scalar(select(Budget).where(Budget.workspace_id==wid,Budget.category_id==data.category_id,Budget.month==data.month,Budget.currency==data.currency))
    if b: b.amount=data.amount
    else: s.add(Budget(workspace_id=wid,**data.model_dump()))
    s.commit(); return {'ok':True}

@app.delete('/api/workspaces/{wid}/budgets/{bid}')
def budget_delete(wid:uuid.UUID,bid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); b=s.scalar(select(Budget).where(Budget.id==bid,Budget.workspace_id==wid))
    if not b: raise HTTPException(404,'Budget not found')
    s.delete(b); s.commit(); return {'ok':True}

@app.get('/api/ai/status')
def ai_status(p:User=Depends(user)):
    return {'configured':bool(os.getenv('GROQ_API_KEY')),'provider':'Groq','model':os.getenv('GROQ_MODEL','openai/gpt-oss-120b')}

class AIInput(Input):
    merchant:str=Field(min_length=1,max_length=200)
    description:str=Field(default='',max_length=1000)

@app.post('/api/workspaces/{wid}/categorize')
def categorize(wid:uuid.UUID,data:AIInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True)
    rule=s.scalar(select(MerchantRule).where(MerchantRule.workspace_id==wid,MerchantRule.merchant==data.merchant.casefold()))
    if rule:
        c=s.get(Category,rule.category_id)
        return {'category':c.name,'category_id':str(c.id),'reason':'Your saved merchant rule','uncertain':False,'source':'rule'}
    throttle(('ai',str(p.id)),8); throttle(('ai-global',),15)
    cats=list(s.scalars(select(Category).where(Category.workspace_id==wid).order_by(Category.name).limit(60)))
    if not cats: raise HTTPException(422,'Create a category first')
    if not AI_LOCK.acquire(blocking=False): raise HTTPException(429,'Another AI request is running. Retry shortly.')
    try: result=classify(data.merchant,data.description,[c.name for c in cats])
    except ValueError as e: raise HTTPException(503,str(e)) from None
    finally: AI_LOCK.release()
    result['category_id']=next((str(c.id) for c in cats if c.name==result['category']),None)
    result['source']='ai'; return result

class CSVInput(Input):
    content:str=Field(max_length=1_000_000)
    currency:Literal['INR','USD','EUR','GBP']='INR'

class CSVCommit(CSVInput):
    skip_duplicates:bool=True

def parse_csv(s,wid,data):
    try:
        reader=csv.DictReader(io.StringIO(data.content.lstrip('\ufeff')))
        if not reader.fieldnames or not {'date','merchant','amount'}.issubset(reader.fieldnames): raise HTTPException(422,'CSV requires date, merchant, amount headers. Optional: kind, description, category, currency.')
        cats={c.name.casefold():c.id for c in s.scalars(select(Category).where(Category.workspace_id==wid))}
        rows=[]; errors=[]; occurrences=defaultdict(int)
        for n,row in enumerate(reader,2):
            if n>501: raise HTTPException(422,'Import at most 500 rows at a time')
            try:
                category_name=(row.get('category') or '').strip()
                if category_name and category_name.casefold() not in cats: raise ValueError('Unknown category; create it first or leave the category blank')
                t=TransactionInput(date=row['date'],merchant=row['merchant'],amount=row['amount'],kind=row.get('kind') or 'expense',description=row.get('description') or '',currency=row.get('currency') or data.currency,category_id=cats.get(category_name.casefold()))
                # Occurrence index retains legitimate identical rows inside one statement.
                identity='|'.join([str(wid),t.date.isoformat(),format(t.amount,'.2f'),t.currency,t.kind,t.merchant.casefold(),t.description])
                occurrences[identity]+=1
                key=hashlib.sha256((identity+'|'+str(occurrences[identity])).encode()).hexdigest()
                existing=s.scalar(select(Transaction.id).where(Transaction.import_key==key))
                similar=s.scalar(select(Transaction.id).where(Transaction.workspace_id==wid,Transaction.date==t.date,Transaction.amount==t.amount,Transaction.currency==t.currency,Transaction.kind==t.kind,func.lower(Transaction.merchant)==t.merchant.lower()))
                rows.append({'line':n,'data':t,'key':key,'duplicate':bool(existing or similar),'exact':bool(existing)})
            except (ValueError,TypeError): errors.append({'line':n,'message':'Invalid row: use YYYY-MM-DD, positive amount with at most 2 decimals, supported currency/type, and a known category.'})
        return rows,errors
    except csv.Error: raise HTTPException(422,'Invalid CSV') from None

@app.post('/api/workspaces/{wid}/import/preview')
def import_preview(wid:uuid.UUID,data:CSVInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); rows,errors=parse_csv(s,wid,data)
    return {'rows':[{'line':r['line'],**r['data'].model_dump(mode='json'),'duplicate':r['duplicate']} for r in rows],'errors':errors}

@app.post('/api/workspaces/{wid}/import/commit')
def import_commit(wid:uuid.UUID,data:CSVCommit,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True)
    # Serialize imports for a workspace; repeated imports remain idempotent.
    s.execute(select(Workspace).where(Workspace.id==wid).with_for_update())
    rows,errors=parse_csv(s,wid,data)
    if errors: raise HTTPException(422,'Correct invalid rows before importing')
    added=0; skipped=0
    for r in rows:
        if r['exact'] or (r['duplicate'] and data.skip_duplicates): skipped+=1; continue
        s.add(Transaction(workspace_id=wid,created_by_user_id=p.id,import_key=r['key'],**assign(s,wid,r['data']))); added+=1
    s.commit(); return {'imported':added,'skipped':skipped}

@app.get('/api/workspaces/{wid}/export')
def export(wid:uuid.UUID,month:str,currency:Literal['INR','USD','EUR','GBP']='INR',s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid); out=io.StringIO(); writer=csv.writer(out)
    writer.writerow(['date','merchant','amount','currency','kind','description','category'])
    cats={c.id:c.name for c in s.scalars(select(Category).where(Category.workspace_id==wid))}
    def safe(v):
        v=str(v)
        return "'"+v if v.lstrip().startswith(('=','+','-','@','\t','\r')) else v
    for t in s.scalars(filtered(wid,month,currency).order_by(Transaction.date)):
        writer.writerow([t.date,safe(t.merchant),t.amount,t.currency,t.kind,safe(t.description),safe(cats.get(t.category_id,''))])
    return Response(out.getvalue(),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="penny-{month}-{currency}.csv"'})

@app.get('/api/workspaces/{wid}/members')
def members(wid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    rows=s.execute(select(User.email,WorkspaceMembership.role).join(WorkspaceMembership,User.id==WorkspaceMembership.user_id).where(WorkspaceMembership.workspace_id==wid)).all()
    return [{'email':email,'role':role} for email,role in rows]

class InviteInput(Input):
    email:EmailStr
    role:Literal['member','viewer']='member'

@app.post('/api/workspaces/{wid}/invitations')
def invite(wid:uuid.UUID,data:InviteInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,admin=True); token=secrets.token_urlsafe(32)
    s.add(WorkspaceInvitation(workspace_id=wid,invited_email=data.email.lower(),token_hash=hashlib.sha256(token.encode()).hexdigest(),role=data.role,invited_by_user_id=p.id,expires_at=datetime.now(timezone.utc)+timedelta(days=7)))
    s.commit(); return {'token':token,'expires_in_days':7}

class AcceptInput(Input): token:str=Field(min_length=20,max_length=200)

@app.post('/api/invitations/accept')
def accept(data:AcceptInput,s:Session=Depends(db),p:User=Depends(user)):
    invite=s.scalar(select(WorkspaceInvitation).where(WorkspaceInvitation.token_hash==hashlib.sha256(data.token.encode()).hexdigest()).with_for_update())
    if not invite or invite.invited_email!=p.email.lower() or invite.accepted_at or invite.expires_at<=datetime.now(timezone.utc): raise HTTPException(400,'Invitation invalid, expired, or for a different email')
    if not s.scalar(select(WorkspaceMembership.id).where(WorkspaceMembership.workspace_id==invite.workspace_id,WorkspaceMembership.user_id==p.id)):
        s.add(WorkspaceMembership(workspace_id=invite.workspace_id,user_id=p.id,role=invite.role))
    invite.accepted_at=datetime.now(timezone.utc); s.commit(); return {'ok':True}
