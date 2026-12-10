"""Exact five-original metadata bindings in the EXISTING private native store.

No grants, original bytes, authority, new authentication or ordinary-inbox
exceptions. Installing a fixed plan is a separate production approval. Source
owner and the authenticated review actor are deliberately distinct identities.
"""
from copy import deepcopy
import re,json

from .drive_run_state import StateError
from .page_receipt_model import digest

KEY='receipt_shared_source_bindings_v1'
FIELDS='id,mimeType,parents,version,trashed,size,sha256Checksum,owners(emailAddress),permissions(type,emailAddress,role,deleted)'


def require(value):
    if not value:raise StateError('review_shared_source_binding_changed')


def metadata(value):
    """Comparable provider fields, independent of permission ordering/caller."""
    try:
        required={'id','mimeType','parents','version','trashed','size','sha256Checksum','owners','permissions'}
        require(type(value) is dict and required<=value.keys() and value['trashed'] is False)
        require(re.fullmatch('[A-Za-z0-9_-]{10,150}',value['id']) and value['mimeType'] in {'application/pdf','image/png','image/jpeg','image/heic','image/heif'}
            and re.fullmatch('[1-9][0-9]*',value['version']) and re.fullmatch('[a-f0-9]{64}',value['sha256Checksum'])
            and re.fullmatch('[1-9][0-9]*',value['size']) and int(value['size'])<=50*1024*1024
            and type(value['parents']) is list and len(value['parents'])==1
            and re.fullmatch('[A-Za-z0-9_-]{10,150}',value['parents'][0])
            and type(value['owners']) is list and len(value['owners'])==1
            and set(value['owners'][0])=={'emailAddress'})
        permissions=value['permissions'];require(type(permissions) is list and 2<=len(permissions)<=20)
        roles=[]
        for permission in permissions:
            require(type(permission) is dict and permission.get('type')=='user' and permission.get('deleted',False) is False
                and permission.get('role') in {'owner','writer','reader'} and type(permission.get('emailAddress')) is str
                and re.fullmatch(r'[^@\s]+@[^@\s]+',permission['emailAddress']))
            roles.append(dict(type='user',emailAddress=permission['emailAddress'],role=permission['role']))
        require(len({p['emailAddress'] for p in roles})==len(roles)
            and [p['emailAddress'] for p in roles if p['role']=='owner']==[value['owners'][0]['emailAddress']])
        return {**{k:deepcopy(value[k]) for k in required-{'permissions'}},'permissions':sorted(roles,key=lambda r:r['emailAddress'])}
    except (ValueError,TypeError,KeyError):raise StateError('review_shared_source_binding_changed') from None


def all_bindings(plan):
    return plan['bindings']+plan.get('owned_bindings',[])


def validate_plan(plan,actor_email,service_account_email):
    try:
        keys={'schema','actor_email','service_account_email','bindings','digest'}
        require(type(plan) is dict and set(plan) in (keys,keys|{'owned_bindings'})
            and plan['schema']==KEY and plan['actor_email']==actor_email and plan['service_account_email']==service_account_email
            and actor_email!=service_account_email and all(type(x) is str and re.fullmatch(r'[^@\s]+@[^@\s]+',x)
                for x in (actor_email,service_account_email))
            and plan['digest']==digest({k:v for k,v in plan.items() if k!='digest'})
            and type(plan['bindings']) is list and len(plan['bindings'])==5)
        require('owned_bindings' not in plan or type(plan['owned_bindings']) is list and len(plan['owned_bindings'])==4)
        sources=set();refs=set()
        for number,binding in enumerate(all_bindings(plan)):
            require(type(binding) is dict and set(binding)=={'metadata','native_refs','evidence_digest'})
            observed=metadata(binding['metadata']);require(observed==binding['metadata']
                and type(binding['evidence_digest']) is str and re.fullmatch('[a-f0-9]{64}',binding['evidence_digest'])
                and (observed['owners'][0]['emailAddress']!=actor_email and observed['mimeType']=='application/pdf' if number<5 else observed['owners'][0]['emailAddress']==actor_email)
                and all(any(p['emailAddress']==mail and p['role']==role for p in observed['permissions']) for mail,role in
                    ((actor_email,'writer' if number<5 else 'owner'),(service_account_email,'writer'))))
            sid=observed['id'];require(sid not in sources);sources.add(sid)
            require(type(binding['native_refs']) is list and 1<=len(binding['native_refs'])<=128)
            for ref in binding['native_refs']:
                require(type(ref) is dict and set(ref)=={'namespace','key','snapshot_digest','source_digest'}
                    and ref['namespace'] in {'receipt_confirmation','pdf_registry'} and type(ref['key']) is str and 1<=len(ref['key'])<=500
                    and (number<5 or ref['namespace']=='receipt_confirmation')
                    and all(type(ref[k]) is str and re.fullmatch('[a-f0-9]{64}',ref[k]) for k in ('snapshot_digest','source_digest')))
                identity=(ref['namespace'],ref['key']);require(identity not in refs);refs.add(identity)
    except (ValueError,TypeError,KeyError):raise StateError('review_shared_source_binding_changed') from None
    return plan


class SharedSourceBindings:
    def __init__(self,*,read_installed,expected_digest,actor_email,service_account_email,read_identities,owner_metadata,sa_metadata,native_file_id=None,stage_enabled=False,read_identity_root=None):
        self.read_installed=read_installed;self.expected_digest=expected_digest
        self.actor_email,self.service_account_email=actor_email,service_account_email
        self.read_identities,self.owner_metadata,self.sa_metadata=read_identities,owner_metadata,sa_metadata
        self.native_file_id=native_file_id
        self.read_identity_root=read_identity_root or (lambda:{})
        self._identity_pins={}
        require(type(stage_enabled) is bool);self.stage_enabled=stage_enabled
        self._plan()

    def _plan(self):
        plan=deepcopy(self.read_installed())
        validate_plan(plan,self.actor_email,self.service_account_email);require(plan['digest']==self.expected_digest)
        return plan

    def contains_source(self,source_id):
        return any(binding['metadata']['id']==source_id for binding in all_bindings(self._plan()))

    def receiver_binding(self):
        if type(self.native_file_id) is not str or not re.fullmatch('[A-Za-z0-9_-]{10,150}',self.native_file_id):
            raise StateError('review_shared_source_receiver_upgrade_required')
        return dict(shared_source_bindings='native-five-v1',shared_source_binding_digest=self.expected_digest,
            shared_source_native_file_id=self.native_file_id)

    def verify_medical(self,native_ref,native_source):
        # This rollout binds only the existing owner's fixed legacy medical
        # item. A foreign source's metadata permission cannot enter this path.
        require(type(native_ref) is dict and native_ref.get('namespace')=='receipt_confirmation'
            and any(b['metadata']['id']==native_source.get('source_id') for b in self._plan().get('owned_bindings',[])))
        proof=self.verify(native_ref,native_source);proof['source']['classification']='medical'
        return proof

    def verify(self,native_ref,native_source,*,first_observation=None):
        plan=self._plan()
        require(type(native_ref) is dict and set(native_ref)=={'namespace','key','snapshot_digest'} and type(native_source) is dict)
        matches=[binding for binding in all_bindings(plan) if any(all(ref[k]==native_ref[k] for k in native_ref)
            and ref['source_digest']==digest(native_source) for ref in binding['native_refs'])]
        require(len(matches)==1);binding=matches[0];expected=binding['metadata'];sid=expected['id']
        require((native_source.get('source_id') or native_source.get('source_file_id'))==sid
            and (native_source.get('sha256') or native_source.get('source_content_hash'))==expected['sha256Checksum'])
        # Do not GET arbitrary shared files before resolving the exact installed
        # native key/snapshot/source binding. Identity is the existing OAuth/SA,
        # never a request field or a new credential issuer.
        require(self.read_identities()==dict(actor_email=self.actor_email,service_account_email=self.service_account_email))
        from . import receipt_source_identity as identity
        logical=dict(source_id=sid,version=expected['version'],sha256=expected['sha256Checksum'],mime_type=expected['mimeType'],
                     classification='medical' if native_source.get('classification')=='medical' else 'unknown')
        baseline=identity.lookup(self.read_identity_root(),logical)
        if baseline is not None:
            require(baseline['legacy_metadata']==expected)
            owners=[];accounts=[]
            for _ in range(2):
                owners.append(self.owner_metadata(sid));accounts.append(self.sa_metadata(sid))
                require(self._plan()==plan and identity.lookup(self.read_identity_root(),logical)==baseline)
            key=digest(logical)
            proof=identity.verify(baseline,owners,accounts,pin=self._identity_pins.get(key))
            if first_observation is not None:
                require(type(first_observation) is dict and all(first_observation.get(k)==proof['owner'].get(k)
                    for k in first_observation if k in proof['owner'] and k!='permissions'))
                if 'permissions' in first_observation:require(metadata(first_observation)==metadata(proof['owner']))
            self._identity_pins[key]=proof
            return dict(source=logical,observation=proof,evidence_digest=binding['evidence_digest'],binding_digest=plan['digest'],
                        financial_authority=False,source_action_authority=False,ai_authority=False)
        if first_observation is not None:
            require(type(first_observation) is dict and all(first_observation.get(k)==v for k,v in expected.items() if k!='permissions'))
            if 'permissions' in first_observation:require(metadata(first_observation)==expected)
        for _ in range(2):
            require(metadata(self.owner_metadata(sid))==expected and metadata(self.sa_metadata(sid))==expected)
            require(self._plan()==plan)
        classification='medical' if native_source.get('classification')=='medical' else 'unknown'
        return dict(source=dict(source_id=sid,version=expected['version'],sha256=expected['sha256Checksum'],mime_type=expected['mimeType'],classification=classification),
            evidence_digest=binding['evidence_digest'],binding_digest=plan['digest'],financial_authority=False,source_action_authority=False,ai_authority=False)


def open_existing(env,settings):
    """Opt-in pointer to the existing native store; no credential relay/new IO.

    Missing configuration keeps every historical ordinary-owner gate intact.
    A configured missing/stale plan fails closed instead of falling back.
    """
    raw=env.get('GOOGLE_RECEIPT_OWNER_TOKEN_JSON')
    if not raw:return None
    try:
        info=json.loads(raw);require(type(info) is dict)
        stage_requested=info.get('review_shared_source_migration',False);require(type(stage_requested) is bool)
        config=info.get('review_shared_sources')
        if config is None:
            require(not stage_requested);return None
        stage_enabled=(stage_requested and env.get('GITHUB_EVENT_NAME')=='workflow_dispatch'
            and env.get('MANUAL_SCOPE')=='drive_receipts' and env.get('MANUAL_MODE')=='apply'
            and env.get('GITHUB_RUN_ATTEMPT')=='1' and env.get('RUNNER_DEBUG')!='1')
        require(type(config) is dict and set(config)=={'schema','native_file_id','digest'} and config['schema']==KEY
            and type(config['native_file_id']) is str and re.fullmatch('[A-Za-z0-9_-]{10,150}',config['native_file_id'])
            and type(config['digest']) is str and re.fullmatch('[a-f0-9]{64}',config['digest']))
    except (ValueError,TypeError,KeyError):raise StateError('review_shared_source_binding_changed') from None
    from .receipt_confirmation_production import open_context
    from .receipt_hosted_review import _open_port
    from .receipt_purpose_owner import review_source_folder
    from .google_clients import read_only_drive_service
    from .receipt_reimport_production import ReimportStore
    from .receipt_source_identity import FIELDS as identity_fields
    current,native,_,_=open_context(env,False)
    require(current.spreadsheet_id==settings.spreadsheet_id and native.transport.binding.file_id==config['native_file_id'])
    port,_=_open_port(env,native.value['manifest'],settings.spreadsheet_id,review_source_folder(current,native,env))
    reader=read_only_drive_service()
    def installed_root():
        fresh=ReimportStore(native.transport,native.expected_digest,settings.spreadsheet_id)
        # A metadata observer is not a mutation owner. Reopening ReceiptOwner
        # here would reject the very in-flight native request whose source is
        # being verified, after its durable started record has been saved.
        # This callback exposes only the fixed plan, never requests or a save
        # method. Stage/register still enter through the unchanged owner guard;
        # resuming any started/UNKNOWN attempt remains forbidden.
        state=fresh.value.get('receipt_hosted_v1')
        require(type(state) is dict and state.get('schema')=='receipt_hosted_v1' and state.get('enabled') is True
            and state.get('stopped') is False and type(state.get('financial_write_enabled')) is bool)
        require(KEY in fresh.value);return fresh.value
    def installed(): return installed_root()[KEY]
    plan=installed()
    def identities():
        response=port.session.get('https://www.googleapis.com/drive/v3/about',params=dict(fields='user(emailAddress)'),timeout=30,allow_redirects=False)
        require(response.status_code==200)
        sa=reader.about().get(fields='user(emailAddress)').execute(num_retries=0)
        return dict(actor_email=response.json()['user']['emailAddress'],service_account_email=sa['user']['emailAddress'])
    def owner_metadata(sid):
        response=port.session.get('https://www.googleapis.com/drive/v3/files/'+sid,params=dict(fields=identity_fields),timeout=30,allow_redirects=False)
        require(response.status_code==200);return response.json()
    return SharedSourceBindings(read_installed=installed,expected_digest=config['digest'],actor_email=native.value['manifest']['owner_email'],
        service_account_email=plan['service_account_email'],read_identities=identities,owner_metadata=owner_metadata,
        sa_metadata=lambda sid:reader.files().get(fileId=sid,fields=identity_fields).execute(num_retries=0),
        native_file_id=native.transport.binding.file_id,stage_enabled=stage_enabled,read_identity_root=installed_root)
