"""Local offline checks. CSV is UTF-8, JSON numbers are read as decimals."""
import argparse
import csv
import json
import sys
from decimal import Decimal as D, ROUND_HALF_UP, getcontext
from pathlib import Path
from statistics import median

getcontext().prec = 40

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def num(x):
    require(type(x) in (str, int, D), '数值必须是十进制数字')
    v = D(x)
    require(v.is_finite(), '禁止空值或非有限数值')
    return v

def fields(row, names):
    return [num(row[k]) for k in names.split()]

def money(v):
    return v.quantize(D('0.01'), rounding=ROUND_HALF_UP)

def compare(old, new, keys):
    require(keys and all(keys) and len(keys) == len(set(keys)), '请指定不重复的联合键')
    def read(path):
        require(Path(path).stat().st_size <= 32*1024**2, '仅用于每份不超过 32 MiB 的样本，整批请用项目原有对账流程')
        result = {}
        with open(path, encoding='utf-8-sig', newline='') as f:
            rows = csv.reader(f, strict=True)
            header = next(rows, [])
            require(header and all(h.strip() for h in header) and len(set(header))==len(header), '空表头或重复列')
            require(set(keys)<=set(header) and set(header)-set(keys), '缺少定位列或没有比较字段')
            for index, line in enumerate(rows,1):
                require(index<=100000 and index*len(header)<=1000000, '超过十万行或百万单元格，请走整批对账')
                require(len(line)==len(header), f'{path} 第 {rows.line_num} 行列数错误')
                row = dict(zip(header,line))
                k = tuple(row.pop(x) for x in keys)
                require(all(x.strip() for x in k), f'{path} 第 {rows.line_num} 行空键')
                result.setdefault(k,[]).append(row)
        require(result, '无数据，不能确认通过')
        return set(header), result
    s,a = read(old)
    t,b = read(new)
    require(s==t, f'列不一致 {s^t}')
    issues = []
    for k in sorted(a.keys()|b.keys()):
        x,y = a.get(k,[]), b.get(k,[])
        if len(x)!=1 or len(y)!=1:
            issues.append(dict(key=k,old_count=len(x),new_count=len(y)))
        else:
            diff = {c:[v,y[0][c]] for c,v in x[0].items() if v!=y[0][c]}
            if diff:
                issues.append(dict(key=k,diff=diff))
    return dict(ok=not issues, old_rows=sum(map(len,a.values())),new_rows=sum(map(len,b.values())),issues=issues)

def balance(r):
    result={}
    for k in ('qty','amt'):
        a,b,c,d=fields(r[k],'opening increase decrease closing')
        result[k+'_gap']=a+b-c-d
    result['zero_qty_with_amt']=num(r['qty']['closing'])==0 and num(r['amt']['closing'])!=0
    return dict(ok=not any(result.values()), **result)

def w105(r):
    # Candidates have been filtered by the caller. Never infer warehouse/date from a bare price.
    q,p,h=fields(r,'quantity batch_price previous_price')
    require(q>0 and h>=0,'本试算只支持正向入库与非负的历史价格')
    price,source=(p,'CBPrice') if p>0 else (h,'V_CBQC' if h>0 else '未取价')
    return dict(source=source,price=price,amount=money(q*price),review=source!='CBPrice')

def fee(r):
    q=a=D(0)
    for row in r['lines']:
        qty,amount,base=fields(row,'quantity amount base_type')
        sign=-1 if base==20 else 1
        q+=qty*sign
        a+=amount*sign
    require(q>0,'净数量不为正，不能生成 #FZ 价格')
    return dict(net_qty=q,net_amount=a,fyprice=a*1000/q)

def margin(r):
    q0,p0,c0,q1,p1,c1=fields(r,'q0 p0 c0 q1 p1 c1')
    require(q0>0 and q1>0 and p0>0 and p1>0,'请单列新品、停产、零收入或净退回')
    g0=q0*(p0-c0)
    g1=q1*(p1-c1)
    volume=(q1-q0)*(p0-c0)
    price=q1*(p1-p0)
    cost=q1*(c0-c1)
    return dict(gp0=g0,gp1=g1,delta=g1-g0,volume=volume,price=price,cost=cost,
                residual=g1-g0-volume-price-cost,rate_delta_pp=((p1-c1)/p1-(p0-c0)/p0)*100)

def timing(r):
    x,y=([num(i) for i in r[k]] for k in ('old','new'))
    require(len(x)==len(y) and len(x)>0 and min(x+y)>0,'相同次数和正耗时是比较前提')
    a,b=median(x),median(y)
    ans=dict(n=len(x),old=a,new=b,change_pct=(b-a)*100/a,slower=b>a)
    if 'max_change_pct' in r:
        ans['ok']=ans['change_pct']<=num(r['max_change_pct'])
    return ans

def distinct(pairs):
    obj={}
    for k,v in pairs:
        require(k not in obj, '重复字段 '+k)
        obj[k]=v
    return obj

def main():
    commands=dict(balance=balance,w105=w105,fee=fee,margin=margin,timing=timing)
    p=argparse.ArgumentParser(description='新洁能 · 离线对账和试算')
    sub=p.add_subparsers(dest='mode',required=True)
    for n in commands:
        sub.add_parser(n).add_argument('input',type=Path)
    c=sub.add_parser('compare')
    c.add_argument('old')
    c.add_argument('new')
    c.add_argument('--keys',nargs='+',required=True)
    args=p.parse_args()
    if args.mode=='compare':
        result=[compare(args.old,args.new,args.keys)]
    else:
        rows=json.loads(args.input.read_text(encoding='utf-8-sig'),parse_float=D,object_pairs_hook=distinct)
        require(isinstance(rows,list) and rows,'请输入非空 JSON 数组')
        result=[]
        seen=set()
        for row in rows:
            k=row['id']
            require(isinstance(k,str) and k.strip() and k not in seen,'每行 id 应为唯一非空文本')
            seen.add(k)
            result.append(dict(id=k,**commands[args.mode](row)))
    print(json.dumps(result,ensure_ascii=False,default=str,indent=2))
    return int(any(row.get('ok') is False or row.get('review') or row.get('residual') for row in result))

if __name__=='__main__':
    try:
        sys.exit(main())
    except (KeyError, TypeError, ValueError, ArithmeticError, OSError, MemoryError, csv.Error) as e:
        print('无法验收，请核对输入或口径：',e,file=sys.stderr)
        sys.exit(2)
