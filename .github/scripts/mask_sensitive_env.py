"""Generated inline in workflows so pinned historical checkouts need no file."""
import json,os,re

def leaves(value,key=''):
    if isinstance(value,dict):
        return [s for k,v in value.items()for s in leaves(v,k)]
    if isinstance(value,list):return [s for v in value for s in leaves(v,key)]
    public={'model','mode','status','purpose','schema','mime_type','classification','operation'}
    return [value]if isinstance(value,str)and key not in public else []

values=[]
for name,raw in os.environ.items():
    if re.search(r'JSON|BINDING|TOKEN|SECRET|PASSWORD|API_KEY|_IDS$',name):
        try:values+=leaves(json.loads(raw))
        except (ValueError,TypeError):values.append(raw)
    values+=re.findall(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',raw)
tokens={p for v in values for p in (v,*v.splitlines())if len(p)>=4 and p.strip()}
for token in sorted(tokens,key=lambda x:(-len(x),x)):
    # Escape command data, including multiline keys and forged workflow syntax.
    safe=token.replace('%','%25').replace('\r','%0D').replace('\n','%0A')
    print('::add-mask::'+safe,flush=True)
