"""Regression: keepForever changes versions, without relaxing metadata checks."""
from copy import deepcopy
import pytest
from app import amazon_pending_recovery as recovery
from app.drive_run_state import StateError
from test_amazon_current_pending_recovery import current_case


def retained(case,monkeypatch):
    record=deepcopy(case[0])
    for source in recovery.TARGETS:
        record['proofs'][source]['metadata_digest']=recovery.digest([source,'approved keepForever version increment'])
    record['anchor']['proofs']=deepcopy(record['proofs'])
    monkeypatch.setattr(recovery,'CURRENT_RETAINED_ANCHOR_SHA256',recovery.digest(record['anchor']))
    def observe():
        value=case[3]()
        for source in recovery.TARGETS:
            if case[2][source].writes==0:value['proofs'][source]['metadata_digest']=record['proofs'][source]['metadata_digest']
        return value
    return record,observe


def test_old_preview_record_still_stops_after_retention_version_change(current_case,monkeypatch):
    _,observe=retained(current_case,monkeypatch)
    with pytest.raises(StateError):
        recovery.recover(current_case[0],current_case[1],current_case[2],observe,lambda:None,mode='release',writer_factory=current_case[4])
    assert not current_case[5] and all(t.writes==0 for t in current_case[2].values())


@pytest.mark.parametrize('mode',['preview','release'])
def test_only_exact_additional_anchor_uses_same_two_marker_engine(current_case,monkeypatch,mode):
    record,observe=retained(current_case,monkeypatch)
    result=recovery.recover(record,current_case[1],current_case[2],observe,lambda:None,mode=mode,writer_factory=current_case[4])
    assert result['success'] and result['financial_write_calls']==0 and result['state_write_requests']==(2 if mode=='release' else 0)
    assert len(current_case[5])==(2 if mode=='release' else 0)


@pytest.mark.parametrize('change',['unreviewed_metadata','financial','rules','binding','payload','unapproved_pin'])
def test_retention_does_not_allow_any_other_drift(current_case,monkeypatch,change):
    record,observe=retained(current_case,monkeypatch)
    if change=='unreviewed_metadata':record['anchor']['proofs']['amazon_gmail']['metadata_digest']='f'*64
    elif change in {'financial','rules'}:record['anchor']['protection'][change]='f'*64
    elif change=='binding':record['anchor']['bindings']['amazon_gmail']['file_id']='other-synthetic-file'
    elif change=='payload':current_case[2]['amazon_gmail'].raw+=b' '
    else:monkeypatch.setattr(recovery,'CURRENT_RETAINED_ANCHOR_SHA256','0'*64)
    with pytest.raises(StateError):
        recovery.recover(record,current_case[1],current_case[2],observe,lambda:None,mode='release',writer_factory=current_case[4])
    assert not current_case[5] and all(t.writes==0 for t in current_case[2].values())
