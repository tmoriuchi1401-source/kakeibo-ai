"""Lossless per-journal interning of repeated generated controls.

Only long strings and complete validation rules are pooled. Source data,
numeric bits, owner values and registration evidence are never summarized.
Archive and native file limits remain the existing limits.
"""
from copy import deepcopy
import re
from . import receipt_review_capacity_cutover as c
from .receipt_review_capacity_restore import snapshot_digest

REF='derived_value_sha256'


def checked_value(value):
    c.require(type(value)is str and len(value)>1000 or type(value)is dict and 'condition'in value)
    return value


def get(pool,key,cache=None):
    from .receipt_capacity_derived_steps import unpack_proposal
    c.require(type(pool)is dict and type(key)is str and re.fullmatch('[a-f0-9]{64}',key)is not None and key in pool)
    if cache is not None and key in cache:return cache[key]
    packet=unpack_proposal(pool[key],raw=True)
    c.require(type(packet)is dict and set(packet)=={'derived_value'})
    value=checked_value(packet['derived_value']);c.require(snapshot_digest(value)==key)
    if cache is not None:cache[key]=value
    return value


def intern(value,pool):
    from .receipt_capacity_derived_steps import pack_proposal
    c.require(type(pool)is dict);cache={}
    def visit(v,key=None):
        if type(v)is str and len(v)>1000 or key=='dataValidation'and type(v)is dict and 'condition'in v:
            checked_value(v);identity=snapshot_digest(v)
            if identity in pool:c.require(get(pool,identity,cache)==v)
            else:pool[identity]=pack_proposal(dict(derived_value=deepcopy(v)))
            return {REF:identity}
        if type(v)is list:return [visit(item)for item in v]
        if type(v)is dict:return {key:visit(item,key)for key,item in v.items()}
        return v
    return visit(value)


def expand(value,pool):
    cache={}
    def visit(v):
        if type(v)is dict and set(v)=={REF}:return deepcopy(get(pool,v[REF],cache))
        if type(v)is list:return [visit(item)for item in v]
        if type(v)is dict:return {key:visit(item)for key,item in v.items()}
        return v
    return visit(value)


def references(value):
    keys=set()
    def visit(v):
        if type(v)is dict and set(v)=={REF}:
            c.require(type(v[REF])is str and re.fullmatch('[a-f0-9]{64}',v[REF])is not None);keys.add(v[REF])
        elif type(v)is list:
            for item in v:visit(item)
        elif type(v)is dict:
            for item in v.values():visit(item)
    visit(value);return keys


def used_by(packets):
    from .receipt_capacity_derived_steps import unpack_proposal
    keys=set()
    for packet in packets:keys.update(references(unpack_proposal(packet,raw=True)))
    return keys


def validate(pool,packets):
    c.require(type(pool)is dict);keys=used_by(packets);c.require(set(pool)==keys);cache={}
    for key in keys:get(pool,key,cache)
    return pool


def prefix(pool,packets):
    keys=used_by(packets);c.require(keys<=set(pool))
    return {key:deepcopy(pool[key])for key in sorted(keys)}
