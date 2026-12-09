import json
from .models import ClientState
import asyncio
import csv
import calendar
import base64
import binascii
import hashlib
import io
import os
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import FastAPI, Depends, HTTPException, Request, Response, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, ValidationError
from sqlalchemy import select, func, or_, delete
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from .database import FirestoreSession, get_firestore_client
from .firestore_store import GoogleAPICallError
Session=FirestoreSession
from .models import User, Workspace, WorkspaceMembership, WorkspaceInvitation, Category, CategoryFavorite, Transaction, Budget, MerchantRule, LoginSession, RecurringTransaction, AccountToken
from .ai import classify, extract_receipt, answer_spending_question, transcribe_voice, parse_transaction_search
from .mailer import mailer_is_configured, send_account_email

app = FastAPI(title='Penny Expense Tracker', version='1.0.0')
ph = PasswordHasher()
DUMMY_HASH = ph.hash(secrets.token_urlsafe(24))
DEFAULT_CATEGORIES = ['Food & dining','Groceries','Transport','Housing','Utilities','Shopping','Health','Entertainment','Education','Travel','Salary','Other']
WORKSPACE_CATEGORIES = {
    'personal': DEFAULT_CATEGORIES + ['Subscriptions'],
    'household': ['Groceries','Food & dining','Housing','Utilities','Transport','Health & medical','Education & childcare','Travel','Home maintenance','Household supplies','Entertainment','Income','Other'],
    'business': ['Inventory & stock','Vendor bills','Payroll','Rent & utilities','Shipping & delivery','Marketing','Software & subscriptions','Equipment','Taxes & fees','Business travel','Customer refunds','Other'],
}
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

@app.exception_handler(GoogleAPICallError)
async def firestore_error(request, exc): return JSONResponse({'detail':'Firebase database operation failed. Please try again.'},status_code=503)

def db():
    try:
        session=FirestoreSession(get_firestore_client())
    except Exception:
        raise HTTPException(503,'Firebase database is not configured') from None
    with session:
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
    for category_name in WORKSPACE_CATEGORIES[kind]: s.add(Category(workspace_id=w.id,created_by_user_id=person.id,name=category_name))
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

class TokenInput(Input): token: str=Field(min_length=20,max_length=256)
class EmailOnly(Input):
    email: EmailStr
    @field_validator('email')
    @classmethod
    def normalize(cls,v): return v.lower()
class ResetPasswordInput(TokenInput): password: str=Field(min_length=10,max_length=128)
class ChangePasswordInput(Input):
    current_password: str=Field(min_length=10,max_length=128)
    new_password: str=Field(min_length=10,max_length=128)

def issue_account_token(s, person, purpose, minutes):
    s.query(AccountToken).filter(AccountToken.user_id==person.id,AccountToken.purpose==purpose,AccountToken.consumed_at.is_(None)).delete(synchronize_session=False)
    raw=secrets.token_urlsafe(32)
    token=AccountToken(user_id=person.id,token_hash=hashlib.sha256(raw.encode()).hexdigest(),purpose=purpose,expires_at=datetime.now(timezone.utc)+timedelta(minutes=minutes))
    s.add(token)
    return raw

def deliver_account_token(person, raw, purpose):
    base=os.getenv('APP_BASE_URL','http://127.0.0.1:8080').rstrip('/')
    return send_account_email(person.email, purpose, f'{base}/#reset={raw}')

@app.post('/api/auth/forgot-password',status_code=202)
def forgot_password(data:EmailOnly,request:Request,s:Session=Depends(db)):
    throttle(('reset',request.client.host),5,3600)
    person=s.scalar(select(User).where(func.lower(User.email)==data.email))
    if person and mailer_is_configured():
        raw=issue_account_token(s,person,'reset_password',30); s.commit()
        try: deliver_account_token(person,raw,'reset_password')
        except Exception: pass
    return {'ok':True,'message':'If an eligible account exists, password reset instructions will be sent.'}

@app.post('/api/auth/reset-password')
def reset_password(data:ResetPasswordInput,response:Response,s:Session=Depends(db)):
    hashed=hashlib.sha256(data.token.encode()).hexdigest()
    token=s.scalar(select(AccountToken).where(AccountToken.token_hash==hashed,AccountToken.purpose=='reset_password',AccountToken.consumed_at.is_(None)).with_for_update())
    if not token or token.expires_at<=datetime.now(timezone.utc): raise HTTPException(400,'This reset link is invalid or expired. Request a new one.')
    person=s.get(User,token.user_id); person.password_hash=ph.hash(data.password); token.consumed_at=datetime.now(timezone.utc)
    s.query(LoginSession).filter(LoginSession.user_id==person.id).delete(synchronize_session=False); s.commit(); response.delete_cookie('penny_session',path='/api')
    return {'ok':True}

@app.post('/api/auth/change-password')
def change_password(data:ChangePasswordInput,request:Request,response:Response,s:Session=Depends(db),p:User=Depends(user)):
    try: ph.verify(p.password_hash,data.current_password)
    except (VerificationError,InvalidHashError): raise HTTPException(400,'Current password is incorrect') from None
    if data.current_password==data.new_password: raise HTTPException(422,'Choose a different new password')
    p.password_hash=ph.hash(data.new_password); s.query(LoginSession).filter(LoginSession.user_id==p.id).delete(synchronize_session=False); s.commit(); response.delete_cookie('penny_session',path='/api')
    return {'ok':True}

@app.get('/api/health')
def health():
    try:
        get_firestore_client().collection('users').limit(1).get()
        status='connected'
    except Exception:
        status='unavailable'
    return {'status':'ok','database':status,'provider':'firebase-firestore','version':'1.0.0'}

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

@app.delete('/api/workspaces/{wid}')
def workspace_delete(wid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    membership=access(s,p,wid,admin=True)
    workspace=s.get(Workspace,wid)
    if membership.role!='owner' or workspace.created_by_user_id!=p.id:
        raise HTTPException(403,'Only the workspace owner can delete it')
    # Remove records that reference categories before the workspace cascade
    # deletes those categories (the composite category foreign keys restrict it).
    for model in (Transaction,RecurringTransaction,Budget,MerchantRule,Category):
        s.execute(delete(model).where(model.workspace_id==wid))
    s.delete(workspace)
    s.commit()
    return {'deleted':True}

@app.get('/api/workspaces/{wid}/categories')
def categories(wid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    favorites=set(s.scalars(select(CategoryFavorite.category_id).where(CategoryFavorite.workspace_id==wid,CategoryFavorite.user_id==p.id)))
    return [{'id':str(c.id),'name':c.name,'favorite':c.id in favorites} for c in s.scalars(select(Category).where(Category.workspace_id==wid).order_by(Category.name))]

class FavoriteInput(Input): favorite:bool

@app.put('/api/workspaces/{wid}/categories/{cid}/favorite')
def category_favorite(wid:uuid.UUID,cid:uuid.UUID,data:FavoriteInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid); category_check(s,wid,cid)
    favorite=s.get(CategoryFavorite,(p.id,wid,cid))
    if data.favorite and not favorite: s.add(CategoryFavorite(user_id=p.id,workspace_id=wid,category_id=cid))
    elif not data.favorite and favorite: s.delete(favorite)
    s.commit(); return {'favorite':data.favorite}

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
def create_transaction(wid:uuid.UUID,data:TransactionInput,request:Request,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True)
    key=request.headers.get('Idempotency-Key')
    state=None
    if key:
        try: uuid.UUID(key)
        except ValueError: raise HTTPException(422,'Invalid save identifier')
        scope=f'save:{wid}:{key}'
        state=s.get(ClientState,(p.id,scope))
        fingerprint=hashlib.sha256(data.model_dump_json().encode()).hexdigest()
        if state:
            saved=json.loads(state.payload)
            if saved['fingerprint']!=fingerprint: raise HTTPException(409,'Save identifier already used for different details')
            return saved['transaction']
    t=Transaction(workspace_id=wid,created_by_user_id=p.id,**assign(s,wid,data)); s.add(t); s.flush()
    result=tx_json(t)
    if key: s.add(ClientState(user_id=p.id,scope=scope,payload=json.dumps({'fingerprint':fingerprint,'transaction':result},default=str)))
    s.commit(); return result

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

@app.get('/api/workspaces/{wid}/duplicate-candidates')
def duplicate_candidates(wid:uuid.UUID,month:str=Query(...,pattern=r'^\d{4}-(0[1-9]|1[0-2])$'),currency:Literal['INR','USD','EUR','GBP']='INR',s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    q=filtered(wid,month,currency)
    groups=defaultdict(list)
    for transaction in s.scalars(q.order_by(Transaction.date,Transaction.created_at,Transaction.id)):
        merchant=' '.join(transaction.merchant.split()).casefold()
        key=(transaction.date,transaction.amount,transaction.kind,merchant)
        groups[key].append(transaction)
    matches=[]
    for (transaction_date,amount,kind,_),rows in groups.items():
        if len(rows)<2: continue
        matches.append({'id':str(rows[0].id),'date':transaction_date.isoformat(),'merchant':rows[0].merchant,'amount':str(amount),'kind':kind,'items':[tx_json(row) for row in rows]})
    matches.sort(key=lambda row:(row['date'],row['merchant'].casefold()),reverse=True)
    return {'month':month,'currency':currency,'groups':matches[:25],'total_groups':len(matches)}

class TransactionSearchInput(Input):
    query:str=Field(min_length=2,max_length=400)
    currency:Literal['INR','USD','EUR','GBP']='INR'

@app.post('/api/workspaces/{wid}/transactions/search')
def transaction_search(wid:uuid.UUID,data:TransactionSearchInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid); throttle(('transaction-search',str(p.id)),8); throttle(('ai-global',),15)
    category_rows=list(s.scalars(select(Category).where(Category.workspace_id==wid).order_by(Category.name).limit(60)))
    if not category_rows: raise HTTPException(422,'Create a category first')
    if not AI_LOCK.acquire(blocking=False): raise HTTPException(429,'Another AI request is running. Retry shortly.')
    try: plan=parse_transaction_search(data.query,[c.name for c in category_rows],date.today(),data.currency)
    except ValueError as exc: raise HTTPException(503,str(exc)) from None
    finally: AI_LOCK.release()
    if not any((plan.merchant,plan.category,plan.kind,plan.date_from,plan.date_to,plan.min_amount is not None,plan.max_amount is not None)):
        raise HTTPException(422,'Add a merchant, category, date, transaction type, or amount to narrow the search')
    statement=select(Transaction).where(Transaction.workspace_id==wid,Transaction.currency==data.currency)
    if plan.merchant:
        escaped=plan.merchant.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        statement=statement.where(or_(Transaction.merchant.ilike(f'%{escaped}%',escape='\\'),Transaction.description.ilike(f'%{escaped}%',escape='\\')))
    if plan.category:
        category_id=next(c.id for c in category_rows if c.name==plan.category)
        statement=statement.where(Transaction.category_id==category_id)
    if plan.kind: statement=statement.where(Transaction.kind==plan.kind)
    if plan.date_from: statement=statement.where(Transaction.date>=plan.date_from)
    if plan.date_to: statement=statement.where(Transaction.date<=plan.date_to)
    if plan.min_amount is not None: statement=statement.where(Transaction.amount>=plan.min_amount)
    if plan.max_amount is not None: statement=statement.where(Transaction.amount<=plan.max_amount)
    total=s.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows=s.scalars(statement.order_by(Transaction.date.desc(),Transaction.created_at.desc(),Transaction.id).limit(100)).all()
    return {'items':[tx_json(t) for t in rows],'total':total,'limit':100,'filters':plan.model_dump(mode='json')}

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

@app.get('/api/workspaces/{wid}/analytics')
def analytics(wid:uuid.UUID,currency:Literal['INR','USD','EUR','GBP']='INR',s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    base=(Transaction.workspace_id==wid,Transaction.currency==currency)
    rows=s.execute(select(Transaction.kind,Transaction.category_id,func.sum(Transaction.amount),func.count()).where(*base).group_by(Transaction.kind,Transaction.category_id)).all()
    totals=defaultdict(Decimal); category_expenses=defaultdict(Decimal); count=0
    for kind,cid,amount,row_count in rows:
        totals[kind]+=amount; count+=row_count
        if kind=='expense': category_expenses[str(cid) if cid else 'uncategorized']+=amount
    names={str(c.id):c.name for c in s.scalars(select(Category).where(Category.workspace_id==wid))}
    categories=[{'name':names.get(cid,'Uncategorized'),'amount':str(amount)} for cid,amount in sorted(category_expenses.items(),key=lambda pair:pair[1],reverse=True)]
    merchants=s.execute(select(Transaction.merchant,func.sum(Transaction.amount),func.count()).where(*base,Transaction.kind=='expense').group_by(Transaction.merchant).order_by(func.sum(Transaction.amount).desc(),Transaction.merchant).limit(8)).all()
    today=date.today(); month_index=today.year*12+today.month-1-11; trend_start=date(month_index//12,month_index%12+1,1)
    # Group by the date column itself. Passing a format string to PostgreSQL's
    # to_char() creates separate bind parameters in SELECT and GROUP BY, which
    # PostgreSQL does not consider the same grouped expression.
    daily_rows=s.execute(select(Transaction.date,func.sum(Transaction.amount)).where(*base,Transaction.kind=='expense',Transaction.date>=trend_start).group_by(Transaction.date)).all()
    monthly_lookup=defaultdict(Decimal)
    for transaction_date,amount in daily_rows:
        monthly_lookup[transaction_date.strftime('%Y-%m')]+=amount
    monthly=[]
    for offset in range(12):
        idx=month_index+offset; month=f'{idx//12:04d}-{idx%12+1:02d}'; monthly.append({'month':month,'expenses':str(monthly_lookup.get(month,Decimal(0)))})
    return {'currency':currency,'count':count,'expense':str(totals['expense']),'income':str(totals['income']),'refund':str(totals['refund']),'transfer':str(totals['transfer']),'expenses_by_category':categories,'top_merchants':[{'merchant':merchant,'amount':str(amount),'count':rows} for merchant,amount,rows in merchants],'monthly_expenses':monthly}

@app.get('/api/workspaces/{wid}/anomalies')
def spending_anomalies(wid:uuid.UUID,currency:Literal['INR','USD','EUR','GBP']='INR',s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    today=date.today(); recent_start=today-timedelta(days=30); baseline_start=recent_start-timedelta(days=180)
    baseline_rows=s.execute(select(Transaction.category_id,func.count(),func.percentile_cont(0.5).within_group(Transaction.amount)).where(Transaction.workspace_id==wid,Transaction.currency==currency,Transaction.kind=='expense',Transaction.category_id.is_not(None),Transaction.date>=baseline_start,Transaction.date<recent_start).group_by(Transaction.category_id)).all()
    baseline={cid:(int(count),Decimal(str(median))) for cid,count,median in baseline_rows if median is not None}
    recent=list(s.scalars(select(Transaction).where(Transaction.workspace_id==wid,Transaction.currency==currency,Transaction.kind=='expense',Transaction.date>=recent_start,Transaction.date<=today).order_by(Transaction.date.desc(),Transaction.created_at.desc()).limit(500)))
    categories={c.id:c.name for c in s.scalars(select(Category).where(Category.workspace_id==wid))}
    minimum_difference={'INR':Decimal('100'),'USD':Decimal('5'),'EUR':Decimal('5'),'GBP':Decimal('5')}[currency]
    alerts=[]
    for transaction in recent:
        history=baseline.get(transaction.category_id)
        if not history or history[0]<3 or history[1]<=0: continue
        count,median=history; ratio=transaction.amount/median
        if ratio<Decimal('2.5') or transaction.amount-median<minimum_difference: continue
        alerts.append({'id':str(transaction.id),'date':transaction.date.isoformat(),'merchant':transaction.merchant,'amount':str(transaction.amount),'category':categories.get(transaction.category_id,'Uncategorized'),'usual_amount':str(median.quantize(Decimal('0.01'))),'multiple':str(ratio.quantize(Decimal('0.1'))),'currency':currency})
    alerts.sort(key=lambda item:Decimal(item['multiple']),reverse=True)
    return {'currency':currency,'alerts':alerts[:10],'history_days':180,'recent_days':30,'minimum_history_transactions':3,'minimum_multiple':'2.5'}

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

@app.get('/api/workspaces/{wid}/budget-suggestions')
def budget_suggestions(wid:uuid.UUID,month:str=Query(...,pattern=r'^\d{4}-(0[1-9]|1[0-2])$'),currency:Literal['INR','USD','EUR','GBP']='INR',s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    target=date.fromisoformat(month+'-01')
    first_index=target.year*12+target.month-1-3
    history_start=date(first_index//12,first_index%12+1,1)
    history_months=[]
    for offset in range(3,0,-1):
        index=target.year*12+target.month-1-offset
        history_months.append(f'{index//12:04d}-{index%12+1:02d}')
    rows=s.execute(select(Transaction.category_id,Transaction.date,Transaction.kind,func.sum(Transaction.amount)).where(Transaction.workspace_id==wid,Transaction.currency==currency,Transaction.kind.in_(('expense','refund')),Transaction.category_id.is_not(None),Transaction.date>=history_start,Transaction.date<target).group_by(Transaction.category_id,Transaction.date,Transaction.kind)).all()
    monthly=defaultdict(lambda:defaultdict(Decimal)); active_months=defaultdict(set)
    for category_id,transaction_date,kind,amount in rows:
        history_month=transaction_date.strftime('%Y-%m')
        monthly[category_id][history_month]+=amount if kind=='expense' else -amount
        if kind=='expense': active_months[category_id].add(history_month)
    names={c.id:c.name for c in s.scalars(select(Category).where(Category.workspace_id==wid))}
    existing={b.category_id:b.amount for b in s.scalars(select(Budget).where(Budget.workspace_id==wid,Budget.month==month,Budget.currency==currency))}
    step=Decimal('100') if currency=='INR' else Decimal('5')
    suggestions=[]
    for category_id,months in monthly.items():
        observed=len(active_months[category_id])
        if observed<2: continue
        average=sum((months.get(history_month,Decimal(0)) for history_month in history_months),Decimal(0))/Decimal(3)
        if average<=0: continue
        suggested=((average*Decimal('1.05')/step).to_integral_value(rounding=ROUND_CEILING)*step).quantize(Decimal('0.01'))
        suggestions.append({'category_id':str(category_id),'category':names.get(category_id,'Category'),'suggested_amount':str(suggested),'average_monthly_spend':str(average.quantize(Decimal('0.01'))),'active_months':observed,'current_budget':str(existing[category_id]) if category_id in existing else None})
    suggestions.sort(key=lambda item:Decimal(item['average_monthly_spend']),reverse=True)
    return {'month':month,'currency':currency,'history_months':history_months,'suggestions':suggestions[:12],'buffer_percent':5,'rounding_step':str(step)}

class RecurringInput(Input):
    merchant:str=Field(min_length=1,max_length=200)
    description:str=Field(default='',max_length=1000)
    amount:Decimal=Field(gt=0,max_digits=14,decimal_places=2)
    currency:Literal['INR','USD','EUR','GBP']='INR'
    kind:Literal['expense','income','refund','transfer']='expense'
    category_id:uuid.UUID|None=None
    cadence:Literal['weekly','monthly']
    next_due:date
    end_date:date|None=None

class RecurringActiveInput(Input):
    active:bool

def recurring_json(item):
    return {'id':str(item.id),'merchant':item.merchant,'description':item.description,'amount':str(item.amount),'currency':item.currency,'kind':item.kind,'category_id':str(item.category_id) if item.category_id else None,'cadence':item.cadence,'next_due':item.next_due.isoformat(),'end_date':item.end_date.isoformat() if item.end_date else None,'active':item.active}

def next_recurring_due(item):
    if item.cadence=='weekly': return item.next_due+timedelta(days=7)
    year=item.next_due.year+(1 if item.next_due.month==12 else 0)
    month=1 if item.next_due.month==12 else item.next_due.month+1
    return date(year,month,min(item.anchor_day,calendar.monthrange(year,month)[1]))

@app.get('/api/workspaces/{wid}/recurrences')
def recurrence_list(wid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    rows=s.scalars(select(RecurringTransaction).where(RecurringTransaction.workspace_id==wid).order_by(RecurringTransaction.active.desc(),RecurringTransaction.next_due,RecurringTransaction.merchant))
    return [recurring_json(item) for item in rows]

@app.post('/api/workspaces/{wid}/recurrences',status_code=201)
def recurrence_create(wid:uuid.UUID,data:RecurringInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); category_check(s,wid,data.category_id)
    if data.end_date and data.end_date<data.next_due: raise HTTPException(422,'End date must be on or after the first due date')
    item=RecurringTransaction(workspace_id=wid,created_by_user_id=p.id,anchor_day=data.next_due.day,**data.model_dump())
    s.add(item); s.commit(); return recurring_json(item)

@app.post('/api/workspaces/{wid}/recurrences/generate')
def recurrence_generate(wid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); today=date.today(); generated=0
    rows=s.scalars(select(RecurringTransaction).where(RecurringTransaction.workspace_id==wid,RecurringTransaction.active.is_(True),RecurringTransaction.next_due<=today).order_by(RecurringTransaction.next_due).with_for_update()).all()
    for item in rows:
        while item.active and item.next_due<=today and generated<100:
            due=item.next_due
            if item.end_date and due>item.end_date:
                item.active=False; break
            s.add(Transaction(workspace_id=wid,created_by_user_id=p.id,category_id=item.category_id,amount=item.amount,currency=item.currency,date=due,merchant=item.merchant,description=item.description,kind=item.kind,category_source='manual' if item.category_id else 'uncategorized'))
            generated+=1; item.next_due=next_recurring_due(item)
            if item.end_date and item.next_due>item.end_date: item.active=False
        if generated>=100: break
    still_due=s.scalar(select(func.count()).select_from(RecurringTransaction).where(RecurringTransaction.workspace_id==wid,RecurringTransaction.active.is_(True),RecurringTransaction.next_due<=today)) or 0
    s.commit(); return {'generated':generated,'still_due':still_due}

@app.patch('/api/workspaces/{wid}/recurrences/{rid}')
def recurrence_active(wid:uuid.UUID,rid:uuid.UUID,data:RecurringActiveInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); item=s.scalar(select(RecurringTransaction).where(RecurringTransaction.id==rid,RecurringTransaction.workspace_id==wid))
    if not item: raise HTTPException(404,'Recurring schedule not found')
    if data.active and item.end_date and item.next_due>item.end_date: raise HTTPException(409,'This schedule has passed its end date. Create a new schedule instead.')
    item.active=data.active; s.commit(); return recurring_json(item)

@app.delete('/api/workspaces/{wid}/recurrences/{rid}')
def recurrence_delete(wid:uuid.UUID,rid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True); item=s.scalar(select(RecurringTransaction).where(RecurringTransaction.id==rid,RecurringTransaction.workspace_id==wid))
    if not item: raise HTTPException(404,'Recurring schedule not found')
    s.delete(item); s.commit(); return {'ok':True}

@app.get('/api/ai/status')
def ai_status(p:User=Depends(user)):
    return {'configured':bool(os.getenv('GROQ_API_KEY')),'provider':'Groq','model':os.getenv('GROQ_MODEL','openai/gpt-oss-120b'),'receipt_model':'qwen/qwen3.8-27b'}

class AssistantMessage(Input):
    role:Literal['user','assistant']
    content:str=Field(min_length=1,max_length=1000)

class AssistantInput(Input):
    language:Literal['en','gu','hi']='en'
    question:str=Field(min_length=1,max_length=500)
    month:str=Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    currency:Literal['INR','USD','EUR','GBP']='INR'
    history:list[AssistantMessage]=Field(default_factory=list,max_length=6)

def assistant_period(s,wid,start,end,currency,categories):
    rows=s.execute(select(Transaction.kind,Transaction.category_id,func.sum(Transaction.amount),func.count()).where(Transaction.workspace_id==wid,Transaction.currency==currency,Transaction.date>=start,Transaction.date<end).group_by(Transaction.kind,Transaction.category_id)).all()
    totals=defaultdict(Decimal); bycat=defaultdict(Decimal); count=0
    for kind,cid,amount,row_count in rows:
        totals[kind]+=amount; count+=row_count
        if kind=='expense': bycat[str(cid) if cid else 'uncategorized']+=amount
        elif kind=='refund': bycat[str(cid) if cid else 'uncategorized']-=amount
    net=totals['expense']-totals['refund']
    return {'month':start.strftime('%Y-%m'),'transaction_count':count,'income':str(totals['income']),'expenses':str(totals['expense']),'refunds':str(totals['refund']),'net_spending':str(net),'categories':[{'name':categories.get(cid,'Uncategorized'),'net_spending':str(amount)} for cid,amount in sorted(bycat.items(),key=lambda pair:pair[1],reverse=True)]},bycat

@app.post('/api/workspaces/{wid}/assistant')
def assistant_question(wid:uuid.UUID,data:AssistantInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid); throttle(('assistant',str(p.id)),8,60); throttle(('ai-global',),15)
    from .ai import chat_intent
    try: plan=chat_intent(data.question,[m.model_dump() for m in data.history])
    except ValueError as exc: raise HTTPException(503,str(exc)) from None
    if plan['intent'] in ('create','edit'):
        access(s,p,wid,write=True)
        target=None
        if plan['intent']=='edit':
            merchant=plan.get('merchant')
            if not merchant: return {'answer':'Which merchant and date should I edit? Include the new amount or details.','suggested_questions':[]}
            q=select(Transaction).where(Transaction.workspace_id==wid,Transaction.currency==data.currency,func.lower(Transaction.merchant)==str(merchant).lower())
            if plan.get('date'):
                try: q=q.where(Transaction.date==date.fromisoformat(plan['date']))
                except ValueError: raise HTTPException(422,'Please give the original date as YYYY-MM-DD')
            matches=list(s.scalars(q.limit(2)))
            if len(matches)!=1: return {'answer':'I could not identify one transaction. Give the exact merchant and original date, plus the change you want. No changes saved.','suggested_questions':[]}
            target=matches[0].id
        draft=prepare_action(wid,ActionRequest(instruction=plan.get('instruction') or data.question,target_id=target,currency=data.currency),s,p)
        return {'answer':'Review this draft, then enter your TPIN to save. Nothing has changed yet.','suggested_questions':[],'draft':draft}
    start=date.fromisoformat(data.month+'-01'); end=(start.replace(day=28)+timedelta(days=4)).replace(day=1)
    previous_end=start; previous_start=(start-timedelta(days=1)).replace(day=1)
    cats={str(c.id):c.name for c in s.scalars(select(Category).where(Category.workspace_id==wid))}
    current,current_bycat=assistant_period(s,wid,start,end,data.currency,cats)
    previous,_=assistant_period(s,wid,previous_start,previous_end,data.currency,cats)
    previous_value=Decimal(previous['net_spending']); current_value=Decimal(current['net_spending']); change=current_value-previous_value
    context={'selected_month':data.month,'currency':data.currency,'selected_month_summary':current,'previous_month_summary':previous,'net_spending_change_from_previous_month':str(change),'budgets':[{'category':cats.get(str(b.category_id),'Category'),'limit':str(b.amount),'spent':str(current_bycat.get(str(b.category_id),Decimal(0))),'remaining':str(b.amount-current_bycat.get(str(b.category_id),Decimal(0)))} for b in s.scalars(select(Budget).where(Budget.workspace_id==wid,Budget.month==data.month,Budget.currency==data.currency))]}
    try:
        with AI_LOCK: result=answer_spending_question(data.question,context,[message.model_dump() for message in data.history],data.language)
    except ValueError as exc: raise HTTPException(503,str(exc)) from None
    return result

@app.post('/api/ai/transcribe')
async def assistant_transcribe(request:Request,language:Literal['en','gu','hi']='en',p:User=Depends(user)):
    throttle(('assistant-voice',str(p.id)),6,60); throttle(('ai-global',),15)
    mime=request.headers.get('content-type','').split(';',1)[0].strip().lower()
    audio=await request.body()
    if not audio: raise HTTPException(422,'No audio recording was received')
    if len(audio)>1_900_000: raise HTTPException(413,'Recording is too large. Keep voice questions under 60 seconds.')
    try:
        def transcribe_locked():
            with AI_LOCK: return transcribe_voice(audio,mime,language)
        text_value=await asyncio.to_thread(transcribe_locked)
    except ValueError as exc: raise HTTPException(503,str(exc)) from None
    return {'text':text_value}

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
    favorite_ids=set(s.scalars(select(CategoryFavorite.category_id).where(CategoryFavorite.workspace_id==wid,CategoryFavorite.user_id==p.id)))
    preferred=[c.name for c in cats if c.id in favorite_ids]
    if not AI_LOCK.acquire(blocking=False): raise HTTPException(429,'Another AI request is running. Retry shortly.')
    try: result=classify(data.merchant,data.description,[c.name for c in cats],preferred)
    except ValueError as e: raise HTTPException(503,str(e)) from None
    finally: AI_LOCK.release()
    result['category_id']=next((str(c.id) for c in cats if c.name==result['category']),None)
    result['source']='ai'; return result

class ReceiptInput(Input):
    mime_type:Literal['image/jpeg','image/png','image/webp']
    image_base64:str=Field(min_length=32,max_length=1_900_000)

@app.post('/api/workspaces/{wid}/receipts/extract')
def receipt_extract(wid:uuid.UUID,data:ReceiptInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True)
    throttle(('receipt',str(p.id)),5); throttle(('receipt-global',),10)
    try: image=base64.b64decode(data.image_base64,validate=True)
    except (binascii.Error,ValueError): raise HTTPException(422,'Receipt image data is invalid') from None
    if not image or len(image)>1_350_000: raise HTTPException(413,'Receipt image must be smaller than 1.35 MB')
    valid={'image/jpeg':image.startswith(b'\xff\xd8\xff'),'image/png':image.startswith(b'\x89PNG\r\n\x1a\n'),'image/webp':len(image)>12 and image.startswith(b'RIFF') and image[8:12]==b'WEBP'}
    if not valid[data.mime_type]: raise HTTPException(422,'File content does not match a supported JPEG, PNG, or WebP image')
    cats=list(s.scalars(select(Category).where(Category.workspace_id==wid).order_by(Category.name).limit(60)))
    if not cats: raise HTTPException(422,'Create a category first')
    if not AI_LOCK.acquire(blocking=False): raise HTTPException(429,'Another AI request is running. Retry shortly.')
    try: result=extract_receipt(image,data.mime_type,[c.name for c in cats])
    except ValueError as e: raise HTTPException(503,str(e)) from None
    finally: AI_LOCK.release()
    result['category_id']=next((str(c.id) for c in cats if c.name==result['category']),None)
    result['source']='ai'; return result

class CSVInput(Input):
    content:str=Field(max_length=1_000_000)
    currency:Literal['INR','USD','EUR','GBP']='INR'

class CSVCommit(CSVInput):
    skip_duplicates:bool=False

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
    rows=s.execute(select(WorkspaceMembership.id,User.email,WorkspaceMembership.role).join(User,User.id==WorkspaceMembership.user_id).where(WorkspaceMembership.workspace_id==wid).order_by(WorkspaceMembership.joined_at)).all()
    return [{'id':str(mid),'email':email,'role':role} for mid,email,role in rows]

@app.delete('/api/workspaces/{wid}/members/{membership_id}')
def member_remove(wid:uuid.UUID,membership_id:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    actor=access(s,p,wid,admin=True)
    target=s.get(WorkspaceMembership,membership_id)
    if not target or target.workspace_id!=wid: raise HTTPException(404,'Workspace member not found')
    if target.role=='owner' or target.user_id==p.id: raise HTTPException(409,'The workspace owner cannot be removed, and members cannot remove themselves here')
    if actor.role=='admin' and target.role=='admin': raise HTTPException(403,'Only the owner can remove an administrator')
    s.delete(target); s.commit(); return {'ok':True}

class InviteInput(Input):
    email:EmailStr
    role:Literal['member','viewer']='member'

@app.post('/api/workspaces/{wid}/invitations')
def invite(wid:uuid.UUID,data:InviteInput,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,admin=True); token=secrets.token_urlsafe(32)
    s.add(WorkspaceInvitation(workspace_id=wid,invited_email=data.email.lower(),token_hash=hashlib.sha256(token.encode()).hexdigest(),role=data.role,invited_by_user_id=p.id,expires_at=datetime.now(timezone.utc)+timedelta(days=7)))
    s.commit(); return {'token':token,'expires_in_days':7}

@app.get('/api/workspaces/{wid}/invitations')
def invitations(wid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,admin=True)
    rows=s.scalars(select(WorkspaceInvitation).where(WorkspaceInvitation.workspace_id==wid,WorkspaceInvitation.accepted_at.is_(None)).order_by(WorkspaceInvitation.created_at.desc()))
    now=datetime.now(timezone.utc)
    return [{'id':str(i.id),'email':i.invited_email,'role':i.role,'expires_at':i.expires_at.isoformat(),'expired':i.expires_at<=now} for i in rows]

@app.delete('/api/workspaces/{wid}/invitations/{invitation_id}')
def invitation_revoke(wid:uuid.UUID,invitation_id:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,admin=True)
    invitation=s.get(WorkspaceInvitation,invitation_id)
    if not invitation or invitation.workspace_id!=wid: raise HTTPException(404,'Pending invitation not found')
    if invitation.accepted_at is not None: raise HTTPException(409,'Accepted invitations cannot be revoked')
    s.delete(invitation); s.commit(); return {'ok':True}

class AcceptInput(Input): token:str=Field(min_length=20,max_length=200)

@app.post('/api/invitations/accept')
def accept(data:AcceptInput,s:Session=Depends(db),p:User=Depends(user)):
    invite=s.scalar(select(WorkspaceInvitation).where(WorkspaceInvitation.token_hash==hashlib.sha256(data.token.encode()).hexdigest()).with_for_update())
    if not invite or invite.invited_email!=p.email.lower() or invite.accepted_at or invite.expires_at<=datetime.now(timezone.utc): raise HTTPException(400,'Invitation invalid, expired, or for a different email')
    if not s.scalar(select(WorkspaceMembership.id).where(WorkspaceMembership.workspace_id==invite.workspace_id,WorkspaceMembership.user_id==p.id)):
        s.add(WorkspaceMembership(workspace_id=invite.workspace_id,user_id=p.id,role=invite.role))
    invite.accepted_at=datetime.now(timezone.utc); s.commit(); return {'ok':True}


class ChartInput(Input):
    kind:Literal['pie','bar','horizontal']
    labels:list[str]=Field(max_length=500)
    values:list[float]=Field(max_length=500)
    currency:Literal['INR','USD','EUR','GBP']='INR'
    dark:bool=False

@app.post('/api/charts/render')
def chart_render(data:ChartInput,p:User=Depends(user)):
    import math
    from .charts import render_chart
    if len(data.labels)!=len(data.values) or any(len(label)>200 for label in data.labels) or any(not math.isfinite(v) or abs(v)>1e16 for v in data.values):
        raise HTTPException(422,'Invalid chart data')
    return Response(render_chart(data.kind,data.labels,data.values,data.currency,data.dark),media_type='image/png',headers={'Cache-Control':'no-store'})

class ReminderState(Input):
    read:list[str]=Field(default_factory=list,max_length=2000)

@app.get('/api/workspaces/{wid}/reminder-state')
def get_reminder_state(wid:uuid.UUID,period:str,currency:Literal['INR','USD','EUR','GBP'],s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    if len(period)!=7: raise HTTPException(422,'Invalid period')
    state=s.get(ClientState,(p.id,f'reminders:{wid}:{period}:{currency}'))
    return json.loads(state.payload) if state else {'read':[]}

@app.put('/api/workspaces/{wid}/reminder-state')
def put_reminder_state(wid:uuid.UUID,period:str,currency:Literal['INR','USD','EUR','GBP'],data:ReminderState,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    if len(period)!=7 or any(len(x)>200 for x in data.read): raise HTTPException(422,'Invalid reminder state')
    scope=f'reminders:{wid}:{period}:{currency}'
    state=s.get(ClientState,(p.id,scope))
    if state: state.payload=data.model_dump_json()
    else: s.add(ClientState(user_id=p.id,scope=scope,payload=data.model_dump_json()))
    s.commit()
    return data

class PinInput(Input):
    current_password:str=Field(min_length=1,max_length=128)
    pin:str=Field(pattern=r'^[0-9]{4}$')

@app.put('/api/auth/transaction-pin')
def setup_pin(data:PinInput,s:Session=Depends(db),p:User=Depends(user)):
    throttle(('pin-setup',str(p.id)),5,900)
    try: ph.verify(p.password_hash,data.current_password)
    except (VerificationError,InvalidHashError): raise HTTPException(403,'Enter your account login password, not your PIN')
    payload=json.dumps({'hash':ph.hash(data.pin),'failures':0,'locked':0})
    state=s.get(ClientState,(p.id,'tpin'))
    if state: state.payload=payload
    else: s.add(ClientState(user_id=p.id,scope='tpin',payload=payload))
    s.commit()
    return {'configured':True}

class ActionRequest(Input):
    instruction:str=Field(min_length=1,max_length=500)
    target_id:uuid.UUID|None=None
    currency:Literal['INR','USD','EUR','GBP']='INR'

@app.post('/api/workspaces/{wid}/action-drafts')
def prepare_action(wid:uuid.UUID,data:ActionRequest,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True);throttle(('action-draft',str(p.id)),8,60)
    original=tx_json(owned_tx(s,wid,data.target_id)) if data.target_id else None
    from .ai import parse_action
    try:
        parsed=parse_action(data.instruction,original,data.currency)
        draft=TransactionInput.model_validate(parsed)
    except (ValueError,ValidationError) as exc: raise HTTPException(422,'Could not prepare complete details. Include merchant, amount and date, then try again.') from None
    category_note=''
    if not draft.category_id:
        rule=s.scalar(select(MerchantRule).where(MerchantRule.workspace_id==wid,MerchantRule.merchant==draft.merchant.casefold()))
        if rule:
            draft.category_id=rule.category_id
            category_note='Using your saved merchant category.'
        else:
            cats=list(s.scalars(select(Category).where(Category.workspace_id==wid)))
            favorite_ids=set(s.scalars(select(CategoryFavorite.category_id).where(CategoryFavorite.workspace_id==wid,CategoryFavorite.user_id==p.id)))
            try:
                with AI_LOCK:
                    suggestion=classify(draft.merchant,draft.description,[c.name for c in cats],[c.name for c in cats if c.id in favorite_ids])
                selected=next((c for c in cats if c.name==suggestion['category']),None)
                if selected:
                    draft.category_id=selected.id;draft.category_source='ai'
                category_note=suggestion['reason']
                if suggestion['uncertain']: category_note='Please review this suggestion. '+category_note
            except ValueError:
                category_note='Category suggestion unavailable. This draft is Uncategorized; cancel to retry or categorize after saving.'
    category_check(s,wid,draft.category_id)
    selected_category=s.get(Category,draft.category_id) if draft.category_id else None
    identifier=str(uuid.uuid4())
    content={'category_name':selected_category.name if selected_category else 'Uncategorized','category_note':category_note,'transaction':draft.model_dump(mode='json'),'original':original,'target_id':str(data.target_id) if data.target_id else None,'expires':time.time()+600,'result':None}
    s.add(ClientState(user_id=p.id,scope=f'draft:{wid}:{identifier}',payload=json.dumps(content)));s.commit()
    return {'id':identifier,**content}

class ActionConfirm(Input):
    pin:str=Field(pattern=r'^[0-9]{4}$')

@app.post('/api/workspaces/{wid}/action-drafts/{draft_id}/confirm')
def confirm_action(wid:uuid.UUID,draft_id:uuid.UUID,data:ActionConfirm,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid,write=True)
    pin=s.scalar(select(ClientState).where(ClientState.user_id==p.id,ClientState.scope=='tpin').with_for_update())
    if not pin: raise HTTPException(403,'Set your TPIN in Settings first')
    protection=json.loads(pin.payload)
    if protection['locked']>time.time(): raise HTTPException(429,'TPIN locked for 15 minutes. Reset in Settings or wait.')
    try: ph.verify(protection['hash'],data.pin)
    except (VerificationError,InvalidHashError):
        protection['failures']+=1
        if protection['failures']>=5: protection.update(failures=0,locked=time.time()+900)
        pin.payload=json.dumps(protection);s.commit();raise HTTPException(403,'Incorrect TPIN')
    state=s.scalar(select(ClientState).where(ClientState.user_id==p.id,ClientState.scope==f'draft:{wid}:{draft_id}').with_for_update())
    if not state: raise HTTPException(404,'Draft not found')
    draft=json.loads(state.payload)
    if draft['result']: return draft['result']
    if draft['expires']<time.time(): raise HTTPException(409,'Draft expired. Prepare a new draft.')
    details=TransactionInput.model_validate(draft['transaction'])
    if draft['target_id']:
        tx=s.scalar(select(Transaction).where(Transaction.id==uuid.UUID(draft['target_id']),Transaction.workspace_id==wid).with_for_update())
        if not tx or tx_json(tx)!=draft['original']: raise HTTPException(409,'Transaction changed. Prepare a new draft.')
        for k,v in assign(s,wid,details).items(): setattr(tx,k,v)
    else:
        tx=Transaction(workspace_id=wid,created_by_user_id=p.id,**assign(s,wid,details));s.add(tx)
    s.flush();result=tx_json(tx);draft['result']=result;state.payload=json.dumps(draft)
    protection.update(failures=0,locked=0);pin.payload=json.dumps(protection);s.commit();return result

class NotificationEntry(Input):
    id:str=Field(min_length=1,max_length=200)
    title:str=Field(max_length=300)
    body:str=Field(max_length=2000)
    type:str=Field(max_length=100)
    page:str=Field(max_length=100)

@app.post('/api/workspaces/{wid}/notification-history')
def record_notifications(wid:uuid.UUID,data:list[NotificationEntry],s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    if len(data)>500: raise HTTPException(422,'Too many notifications')
    for entry in data:
        scope=f'notification:{wid}:'+hashlib.sha256(entry.id.encode()).hexdigest()
        payload=entry.model_dump();payload['saved_at']=datetime.now(timezone.utc).isoformat()
        if not s.get(ClientState,(p.id,scope)):
            s.add(ClientState(user_id=p.id,scope=scope,payload=json.dumps(payload)))
    s.commit();return {'ok':True}

@app.get('/api/workspaces/{wid}/notification-history')
def notification_history(wid:uuid.UUID,s:Session=Depends(db),p:User=Depends(user)):
    access(s,p,wid)
    rows=s.scalars(select(ClientState).where(ClientState.user_id==p.id,ClientState.scope.like(f'notification:{wid}:%')))
    return sorted([json.loads(r.payload) for r in rows],key=lambda r:r['saved_at'],reverse=True)

@app.get('/api/auth/transaction-pin')
def transaction_pin_status(s:Session=Depends(db),p:User=Depends(user)):
    return {'configured':s.get(ClientState,(p.id,'tpin')) is not None}
