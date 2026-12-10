import {useMemo} from 'react';

const colors=['#71946f','#9caf77','#c7aa72','#739d98','#ba8580','#8397b4','#7d8f6b','#bd9270','#8c79a8','#5e9e8a'];
const amountText=(value:number,currency:string)=>`${currency} ${value.toLocaleString('en-IN',{maximumFractionDigits:2})}`;
function shortLabel(label:string){
 if(/^\d{4}-\d{2}$/.test(label))return new Intl.DateTimeFormat('en',{month:'short'}).format(new Date(`${label}-01T00:00:00`));
 return label.length>13?`${label.slice(0,11)}…`:label;
}

export function Plot({kind,labels,values,currency}:{kind:'pie'|'bar'|'horizontal';labels:string[];values:(string|number)[];currency:string}){
 const data=useMemo(()=>labels.map((label,index)=>({label,value:Number(values[index])||0})),[labels,values]);
 const max=Math.max(0,...data.map(item=>item.value));
 const total=data.reduce((sum,item)=>sum+Math.max(0,item.value),0);
 if(!data.length||max<=0)return <p className="muted">No chart data for this selection yet.</p>;

 if(kind==='pie'){
  const radius=66,circumference=2*Math.PI*radius;
  let offset=0;
  return <div style={{display:'flex',alignItems:'center',justifyContent:'center',gap:28,flexWrap:'wrap',padding:'12px 0'}}>
   <svg viewBox="0 0 180 180" role="img" aria-label={`Category breakdown totaling ${amountText(total,currency)}`} style={{width:'min(100%,220px)',height:'auto',flex:'0 1 220px'}}>
    <circle cx="90" cy="90" r={radius} fill="none" stroke="var(--line,#e2e8df)" strokeWidth="26"/>
    {data.map((item,index)=>{const portion=Math.max(0,item.value)/total,here=offset;offset+=portion*circumference;return <circle key={`${item.label}-${index}`} cx="90" cy="90" r={radius} fill="none" stroke={colors[index%colors.length]} strokeWidth="26" strokeDasharray={`${portion*circumference} ${circumference}`} strokeDashoffset={-here} transform="rotate(-90 90 90)"/>})}
    <text x="90" y="86" textAnchor="middle" fill="currentColor" fontSize="11">Total</text><text x="90" y="103" textAnchor="middle" fill="currentColor" fontSize="12" fontWeight="700">{amountText(total,currency)}</text>
   </svg>
   <div style={{display:'grid',gap:8,minWidth:170}}>{data.map((item,index)=><div key={`${item.label}-${index}`} style={{display:'flex',alignItems:'center',gap:8,fontSize:13}}><span aria-hidden="true" style={{width:12,height:12,borderRadius:2,background:colors[index%colors.length],flex:'0 0 auto'}}/><span style={{flex:1}}>{item.label}</span><strong>{Math.round(item.value/total*100)}%</strong></div>)}</div>
  </div>;
 }

 if(kind==='horizontal')return <div style={{display:'grid',gap:14,padding:'12px 0'}}>{data.map((item,index)=><div key={`${item.label}-${index}`} style={{display:'grid',gridTemplateColumns:'minmax(90px, 1fr) minmax(100px, 2fr) auto',alignItems:'center',gap:12,fontSize:13}}><span title={item.label} style={{overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'}}>{item.label}</span><span style={{height:12,borderRadius:99,background:'var(--line,#e2e8df)',overflow:'hidden'}}><span style={{display:'block',height:'100%',width:`${Math.max(0,item.value)/max*100}%`,background:colors[index%colors.length],borderRadius:99}}/></span><strong>{amountText(item.value,currency)}</strong></div>)}</div>;

 return <div role="img" aria-label={`Monthly expenses chart, up to ${amountText(max,currency)}`} style={{height:230,display:'flex',alignItems:'stretch',gap:8,padding:'16px 8px 0',borderBottom:'1px solid var(--line,#e2e8df)',borderLeft:'1px solid var(--line,#e2e8df)'}}>{data.map((item,index)=><div key={`${item.label}-${index}`} title={`${item.label}: ${amountText(item.value,currency)}`} style={{flex:'1 1 0',minWidth:0,display:'flex',flexDirection:'column',justifyContent:'flex-end',alignItems:'center',gap:8}}><span aria-hidden="true" style={{width:'min(100%,42px)',height:`${Math.max(2,item.value/max*100)}%`,background:colors[index%colors.length],borderRadius:'5px 5px 0 0'}}/><small style={{fontSize:11,color:'var(--muted,#6c7d74)'}}>{shortLabel(item.label)}</small></div>)}</div>;
}
