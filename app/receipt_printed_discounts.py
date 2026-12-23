"""Printed discount positions around subtotals, never a balancing inference."""
from dataclasses import dataclass
import re
from .drive_run_state import StateError
from .page_receipt_model import digest


@dataclass(frozen=True)
class PrintedDiscounts:
    before_net: tuple[int, ...]
    after_gross: tuple[int, ...]
    facts_digest: str
    source_digest: str
    evidence_digest: str


LABEL = r'(?:[★*]\s*)?(?:買物袋持参割|(?:割引|値引き?)(?:[0-9]+)?(?:\s*\([0-9]+%\))?)'
AMOUNT = r'\s*¥?\s*([-−▲△]?[0-9][0-9,]*)\s*円?\s*'


def require(value):
    if not value:raise StateError('settlement_printed_discount_positions_required')


def integer(value):
    return int(re.sub('[−▲△]','-',value).replace(',',''))


def positioned_facts(text):
    from .receipt_settlement import _text,printed_facts,_single_total_line
    require(not re.search(r'内税|税含|税込価格',_text(text)))
    lines=_text(text).splitlines()
    def unique(label,*,optional=False,start=0):
        matches=[(i,m) for i,line in enumerate(lines)
                 if i>=start and (m:=re.fullmatch(r'\s*(?:'+label+r')'+AMOUNT,line))]
        if optional and not matches:return None
        require(len(matches)==1)
        return matches[0][0],integer(matches[0][1][1])
    net=unique(r'小計(?:\s*[0-9]+点)?|本体合計(?:\s*\([^\n]*\))?')
    gross=unique(r'税込金額合計|総合計',optional=True)
    if gross is None:
        require(not any(re.match(r'^\s*(?:税込金額合計|総合計)',line)for line in lines))
        gross=_single_total_line(text)
        require(gross is not None)
    payable=unique(r'合計',optional=True) or gross
    require(net[0]<gross[0]<=payable[0])
    before=[];after=[]
    for index,line in enumerate(lines):
        money=re.search(r'(?:^|\s|¥)([-−▲△][0-9][0-9,]*)\s*円?\s*$',line)
        if not money:continue
        match=re.fullmatch(r'\s*'+LABEL+AMOUNT,line)
        require(match is not None)
        amount=integer(match[1]);require(-99999999<=amount<0)
        if index<net[0]:before.append(amount)
        elif gross[0]<index<payable[0]:after.append(amount)
        else:require(False)
    require(len(before)+len(after)<=300)
    require(gross[1]+sum(after)==payable[1])
    final_net=unique(r'[0-9]+%\s*税抜対象額',optional=True,start=payable[0]+1)
    final_tax=unique(r'[0-9]+%\s*税額',optional=True,start=payable[0]+1)
    if after or final_net is not None:
        rates=set(re.findall(r'^\s*([0-9]+)%\s*(?:税抜対象額|税額)',
            '\n'.join(lines[payable[0]+1:]),re.M))
        rate=int(next(iter(rates))) if len(rates)==1 else 0
        require(final_net is not None and final_tax is not None and rate in {8,10}
            and final_net[1]*rate//100==final_tax[1] and final_net[1]+final_tax[1]==payable[1])
    end=max(gross[0],payable[0],final_net[0] if final_net else 0,final_tax[0] if final_tax else 0)
    # Extract printed numeric facts, not a voucher decision. Every negative
    # price row is separately bound above. The caller must retain the FULL
    # source text for the independent voucher/posting policy.
    facts=printed_facts('\n'.join(lines[net[0]:end+1]))
    require((facts.net,facts.gross,facts.payable)==(net[1],gross[1],payable[1]))
    values=[tuple(before),tuple(after),facts.evidence_digest,digest(text)]
    proof=PrintedDiscounts(*values,digest(values))
    return facts,proof


def validate(proof,facts,negative_items):
    require(type(proof)is PrintedDiscounts and type(proof.before_net)is tuple and type(proof.after_gross)is tuple
        and len(proof.before_net)+len(proof.after_gross)<=300
        and all(type(v)is int and -99999999<=v<0 for v in proof.before_net+proof.after_gross)
        and proof.facts_digest==facts.evidence_digest
        and facts.method in {'printed_external_tax','printed_subtotal_tax_bridge'} and facts.voucher_decision is None
        and type(proof.source_digest)is str and re.fullmatch('[a-f0-9]{64}',proof.source_digest)
        and proof.evidence_digest==digest([proof.before_net,proof.after_gross,proof.facts_digest,proof.source_digest]))
    require(tuple(i.amount for i in negative_items)==proof.before_net+proof.after_gross)
    from .receipt_settlement import _text
    require(all(re.fullmatch(LABEL,_text(i.name).strip()) for i in negative_items))
    return proof
