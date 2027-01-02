"""Content/security baselines in the existing native store, never authority.

The legacy source and its version remain immutable. A separately approved
baseline records what was actually observed now, not an invented old revision.
Drive version still pins each execution, including changes between guard calls.
"""
from copy import deepcopy
import re

from .drive_run_state import StateError
from .page_receipt_model import digest

KEY = 'receipt_source_identity_baselines_v1'
SCHEMA = 'receipt-source-identity-v1'
OWNER_POLICY = 'receipt_normal_source_owners_v1'
FIELDS = 'id,mimeType,parents,version,trashed,size,sha256Checksum,headRevisionId,owners(emailAddress),permissions,properties,appProperties,inheritedPermissionsDisabled'
HISTORICAL_MAINTENANCE_FIELDS = FIELDS + ',ownedByMe,capabilities(canShare),permissionIds'
LEGACY = ('id','mimeType','parents','version','trashed','size','sha256Checksum','owners','permissions')
PERMISSION = {'id','type','emailAddress','domain','role','deleted','allowFileDiscovery','expirationTime',
              'pendingOwner','permissionDetails','teamDrivePermissionDetails','view','inheritedPermissionsDisabled'}


def require(value):
    if not value: raise StateError('review_source_identity_changed')


def observation(value):
    """Called only with FIELDS requested; omitted empty property maps are empty.

Keep every returned security attribute, including permission expiry/inheritance.
Display names/photos are not security identity. Unsupported/public roles refuse.
"""
    return _observation(value, minimum_permissions=2)


def _observation(value, *, minimum_permissions):
    try:
        require(type(value) is dict and set(LEGACY) <= value.keys()
                and value['trashed'] is False and re.fullmatch('[A-Za-z0-9_-]{10,150}',value['id'])
                and value['mimeType'] in {'application/pdf','image/png','image/jpeg','image/heic','image/heif'}
                and re.fullmatch('[1-9][0-9]*',value['version'])
                and re.fullmatch('[1-9][0-9]*',value['size']) and int(value['size']) <= 50*1024*1024
                and re.fullmatch('[a-f0-9]{64}',value['sha256Checksum'])
                and type(value.get('headRevisionId')) is str and 1 <= len(value['headRevisionId']) <= 200
                and type(value['parents']) is list and len(value['parents']) == 1
                and re.fullmatch('[A-Za-z0-9_-]{10,150}',value['parents'][0])
                and type(value['owners']) is list and len(value['owners']) == 1
                and set(value['owners'][0]) == {'emailAddress'})
        permissions = value['permissions']
        require(type(permissions) is list and minimum_permissions <= len(permissions) <= 20)
        cleaned = []
        for p in permissions:
            require(type(p) is dict and p.get('type') == 'user' and p.get('deleted',False) is False
                    and set(p) <= PERMISSION | {'kind','displayName','photoLink'}
                    and type(p.get('id')) is str and 1<=len(p['id'])<=200
                    and p.get('pendingOwner',False) is False and 'expirationTime' not in p
                    and p.get('role') in {'owner','writer','reader'} and type(p.get('emailAddress')) is str
                    and re.fullmatch(r'[^@\s]+@[^@\s]+',p['emailAddress']))
            cleaned.append({k:deepcopy(v) for k,v in p.items() if k in PERMISSION})
        cleaned.sort(key=lambda p:p['emailAddress'])
        require(len({p['emailAddress'] for p in cleaned}) == len(cleaned)
                and len({p['id'] for p in cleaned})==len(cleaned)
                and [p['emailAddress'] for p in cleaned if p['role']=='owner'] == [value['owners'][0]['emailAddress']])
        result = {k:deepcopy(value[k]) for k in LEGACY if k != 'permissions'}
        result.update(permissions=cleaned,headRevisionId=value['headRevisionId'])
        inherited=value.get('inheritedPermissionsDisabled',False);require(type(inherited) is bool)
        result['inheritedPermissionsDisabled']=inherited
        for k in ('properties','appProperties'):
            v = value.get(k,{})
            require(type(v) is dict and all(type(a) is str and type(b) is str for a,b in v.items()))
            result[k] = deepcopy(v)
        return result
    except (KeyError,TypeError,ValueError): raise StateError('review_source_identity_changed') from None


def historical_maintenance_observation(value, *, owner_email, catalog_sources):
    """Read a fixed historical original through the existing bound owner."""
    permissions = value.get('permissions') if type(value) is dict else None
    if type(permissions) is not list or len(permissions) != 1:
        return observation(value)
    current = _observation(value, minimum_permissions=1)
    permission, = current['permissions']
    capability = value.get('capabilities')
    require(value.get('ownedByMe') is True and type(capability) is dict
            and capability.get('canShare') is True
            and current['owners'] == [{'emailAddress': owner_email}]
            and permission['role'] == 'owner' and permission['emailAddress'] == owner_email
            and value.get('permissionIds') == [permission['id']]
            and len(catalog_sources) == 1)
    source, = catalog_sources
    require(type(source) is dict and (source.get('source_id'), source.get('version'),
            source.get('sha256'), source.get('mime_type')) == (current['id'], current['version'],
            current['sha256Checksum'], current['mimeType']))
    return dict(current, ownedByMe=True, capabilities={'canShare': True}, permissionIds=[permission['id']])


def without_version(value): return {k:v for k,v in value.items() if k != 'version'}


def legacy(value):
    result = {k:deepcopy(value[k]) for k in LEGACY}
    result['permissions'] = sorted([dict(type=p['type'],emailAddress=p['emailAddress'],role=p['role'])
                                   for p in value['permissions']],key=lambda p:p['emailAddress'])
    return result


def check(record):
    try:
        require(type(record) is dict and set(record) == {'schema','source','legacy_metadata','owner','service_account','approval_reference','evidence_digest','digest'}
                and record['schema'] == SCHEMA and record['digest'] == digest({k:v for k,v in record.items() if k!='digest'})
                and type(record['approval_reference']) is str and 1 <= len(record['approval_reference']) <= 1000
                and re.fullmatch('[a-f0-9]{64}',record['evidence_digest']))
        source,old = record['source'],record['legacy_metadata']
        require(type(source) is dict and type(old) is dict and {'source_id','version','sha256','mime_type','classification'} <= source.keys()
                and source['classification'] in {'normal','unknown','medical'}
                and set(old)==set(LEGACY) and old == legacy(old)
                and (source['source_id'],source['version'],source['sha256'],source['mime_type']) ==
                    (old['id'],old['version'],old['sha256Checksum'],old['mimeType']))
        owner,sa = observation(record['owner']),observation(record['service_account'])
        require(owner == record['owner'] and sa == record['service_account']
                and {k:v for k,v in owner.items() if k!='appProperties'} == {k:v for k,v in sa.items() if k!='appProperties'}
                and without_version(legacy(owner)) == without_version(old)
                and int(owner['version']) >= int(old['version']))
    except (KeyError,TypeError,ValueError): raise StateError('review_source_identity_changed') from None
    return record


def lookup(root,source):
    records = deepcopy(root.get(KEY,{}))
    require(type(records) is dict)
    namespace=root.get('receipt_hosted_v1',{})
    require(type(namespace) is dict and type(namespace.get('records',{})) is dict)
    for hosted in namespace.get('records',{}).values():
        require(type(hosted) is dict)
        if 'source_identity' in hosted:
            record=hosted['source_identity'];check(record);key=digest(record['source'])
            require(record['source']==hosted['source'] and key not in records);records[key]=record
    for key,record in records.items():
        check(record); require(key == digest(record['source']))
    found = records.get(digest(source))
    if found is not None: require(found['source'] == source)
    return found


def verify(record,owners,service_accounts,*,pin=None):
    check(record)
    require(len(owners)==len(service_accounts)==2)
    actual = [observation(v) for v in [*owners,*service_accounts]]
    for current,expected in zip(actual,[record['owner']]*2+[record['service_account']]*2):
        require(without_version(current)==without_version(expected)
                and int(current['version'])>=int(expected['version']))
    require(len({m['version'] for m in actual})==1)
    proof = dict(baseline_digest=record['digest'],owner=actual[0],service_account=actual[2])
    if pin is not None: require(proof==pin)
    return proof


def verify_reader(record,values,reader,*,pin=None):
    """Ordinary owner/SA paths each compare their own app-private attributes."""
    check(record); require(reader in {'owner','service_account'} and len(values)==2)
    actual=[observation(v) for v in values]; expected=record[reader]
    require(actual[0]==actual[1] and without_version(actual[0])==without_version(expected)
            and int(actual[0]['version'])>=int(expected['version']))
    proof=dict(baseline_digest=record['digest'],reader=reader,metadata=actual[0])
    if pin is not None: require(proof==pin)
    return proof


def add_baseline(root,record):
    """Pure proposal. Caller must separately authorize and fence native.save."""
    check(record); source=record['source']; require(lookup(root,source) is None)
    result=deepcopy(root);result.setdefault(KEY,{})[digest(source)]=deepcopy(record)
    return result


def initial_observation(source,owners,accounts):
    """Initial metadata only. UNKNOWN/medical observations grant no AI or write."""
    require(source.get('classification') in {'normal','unknown','medical'} and len(owners)==len(accounts)==2)
    owner,sa=observation(owners[0]),observation(accounts[0])
    require(owner==observation(owners[1]) and sa==observation(accounts[1]) and owner['version']==source['version'])
    record=dict(schema=SCHEMA,source=deepcopy(source),legacy_metadata=legacy(owner),owner=owner,service_account=sa,
                approval_reference='existing ordinary intake initial capture',evidence_digest=digest(dict(source=source,owner=owner,service_account=sa)))
    record['digest']=digest(record);return check(record)


def initial_capture(source,owners,accounts):
    """Only for a newly reserved ordinary source, after the existing privacy gate."""
    require(source.get('classification')=='normal')
    return initial_observation(source,owners,accounts)


def proposed_owner_policy(root):
    """No new principal: exactly the already installed native source owners."""
    from .receipt_shared_sources import KEY,validate_plan,all_bindings
    from .receipt_normal_scope import completed
    manifest=root['manifest'];plan=validate_plan(root[KEY],manifest['owner_email'],manifest['sa_email'])
    normal=completed(root);require(normal is not None)
    value=dict(schema=OWNER_POLICY,folder_id=normal['config']['after_binding']['folder_id'],
        shared_plan_digest=plan['digest'],owners=sorted({manifest['owner_email'],
            *(b['metadata']['owners'][0]['emailAddress'] for b in all_bindings(plan))}))
    value['digest']=digest(value);return value


def check_owner_policy(root):
    if OWNER_POLICY in root:require(root[OWNER_POLICY]==proposed_owner_policy(root))


def admitted_owner(root,metadata,folder):
    """Existing actor/SA access stays required; never infer trust from sharing."""
    current=observation(metadata);manifest=root['manifest'];actor=manifest['owner_email']
    require(current['parents']==[folder]);check_owner_policy(root)
    owner=current['owners'][0]['emailAddress']
    if owner==actor:return True
    policy=root.get(OWNER_POLICY);sa=manifest['sa_email']
    require(policy is not None and policy['folder_id']==folder and owner in policy['owners'])
    require(all(any(p['emailAddress']==mail and p['role']=='writer' for p in current['permissions']) for mail in (actor,sa)))
    return True


def pdf_original(root,planned):
    """Keep the original logical version; current metadata is checked later."""
    lookup(root,{})
    matches=[b for b in root.get(KEY,{}).values()if b['source']['source_id']==planned['source_id']
        and b['source']['sha256']==planned['sha256']and b['source']['classification']=='unknown']
    require(len(matches)<=1)
    source=deepcopy(matches[0]['source'])if matches else{**{k:planned[k]for k in ('source_id','version','sha256','mime_type')},'classification':'unknown'}
    require(set(source)=={'source_id','version','sha256','mime_type','classification'}and source['mime_type']=='application/pdf')
    return source


def normal_pdf_source(root,native_source,basic,observations,pins):
    """Resolve only an already observed normal-inbox metadata baseline."""
    source=pdf_original(root,dict(source_id=native_source['source_file_id'],sha256=native_source['source_content_hash'],version=basic['version'],mime_type='application/pdf'))
    baseline=lookup(root,source)
    if baseline is None:return None
    proof=verify_reader(baseline,observations,'service_account',pin=pins.get(digest(source)))
    current=proof['metadata'];require(all(current[k]==basic[k]for k in basic))
    admitted_owner(root,current,current['parents'][0]);pins[digest(source)]=proof
    return deepcopy(source)
