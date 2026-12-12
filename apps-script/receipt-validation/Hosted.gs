/** Existing owner-only Execution API + ScriptLock; no dispatcher or new auth.
 * API executable access MUST remain MYSELF. EffectiveUser is the authenticated
 * OAuth caller here (the edit trigger separately verifies event.user).
 * No GitHub credential, public run identifier, permit issuer or financial API.
 */
const RECEIPT_ROOT_MAX_TEXT_UNITS_ = 2000000;

function receiptStorageDecodeRoot_(text) {
  const fail=()=>{throw Error('receipt_storage_invalid');};
  const parse=text=>JSON.parse(text,(_key,value)=>{if(typeof value==='number' && !Number.isFinite(value))fail();return value;});
  if(typeof text!=='string' || text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_)fail();
  let root;try{root=parse(text);}catch(_){fail();}
  const marker=root?.receipt_hosted_storage;
  if(root?.schema==='receipt-reimport-v1') {
    if(Object.prototype.hasOwnProperty.call(root,'receipt_hosted_storage'))fail();return root;
  }
  if(root?.schema!=='receipt-reimport-storage-v3' ||
     root.receipt_hosted_v1?.schema!=='receipt_hosted_storage_v3' ||
     !purposeKeys_(marker,['schema','record_count','request_count','text_length','archives']) || marker.schema!=='receipt-hosted-store-v2' ||
     !Number.isSafeInteger(marker.record_count) || marker.record_count<0 || marker.record_count>10000 ||
     !Number.isSafeInteger(marker.request_count) || marker.request_count<0 || marker.request_count>10000 ||
     !Number.isSafeInteger(marker.text_length) || marker.text_length<=0 || marker.text_length>8000000 ||
     !Array.isArray(marker.archives) || !marker.archives.length || marker.archives.length>32)fail();
  const fragments=[];let length=0;
  for(const packed of marker.archives) {
    const fragment=receiptColumnArchiveUnpack_(packed);
    if(!purposeKeys_(fragment,['hosted_fragment']) || typeof fragment.hosted_fragment!=='string' ||
       /[^\x00-\x7f]/.test(fragment.hosted_fragment))fail();
    length+=fragment.hosted_fragment.length;if(length>marker.text_length)fail();fragments.push(fragment.hosted_fragment);
  }
  if(length!==marker.text_length)fail();
  let pairs;try{pairs=parse(fragments.join(''));}catch(_){fail();}
  if(!Array.isArray(pairs) || pairs.length!==marker.record_count+marker.request_count)fail();
  const collections={records:Object.create(null),requests:Object.create(null)},index=Object.create(null),requestIndex=Object.create(null);
  for(const pair of pairs) {
    if(!Array.isArray(pair) || pair.length!==3 || !['records','requests'].includes(pair[0]) || typeof pair[1]!=='string' ||
       Object.hasOwn(collections[pair[0]],pair[1]) || typeof pair[2]!=='string')fail();
    let record;try{record=parse(pair[2]);}catch(_){fail();}
    if(!record || typeof record!=='object' || Array.isArray(record) || typeof record.state!=='string')fail();
    collections[pair[0]][pair[1]]=record;
    if(pair[0]==='records') {
      if(!record.source || typeof record.source!=='object' || Array.isArray(record.source) || record.source.source_id!==pair[1])fail();
      index[pair[1]]={source:record.source,state:record.state};
    } else requestIndex[pair[1]]=Object.fromEntries(['schema','state','phase','kind','purpose','case_id','source_id','snapshot_digest']
      .filter(key=>Object.hasOwn(record,key)).map(key=>[key,record[key]]));
  }
  if(Object.keys(collections.records).length!==marker.record_count || Object.keys(collections.requests).length!==marker.request_count ||
     receiptCanonical_(index)!==receiptCanonical_(root.receipt_hosted_v1.records) ||
     receiptCanonical_(requestIndex)!==receiptCanonical_(root.receipt_hosted_v1.requests))fail();
  root.schema='receipt-reimport-v1';root.receipt_hosted_storage={schema:'receipt-hosted-store-v2'};
  root.receipt_hosted_v1.schema='receipt_hosted_v1';root.receipt_hosted_v1.records=collections.records;
  root.receipt_hosted_v1.requests=collections.requests;return root;
}
/** One approved failed real edit, existing registration core; never a fake edit. */
function receiptHostedRestoreRegistration(command) {
  return receiptSheetsLocked_(()=>{
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties(),hash=v=>receiptSheetsHash_(receiptCanonical_(v)),
      same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),fail=()=>{throw Error('registration_restoration_changed');};
    receiptReviewRegisterAllowed_();receiptReviewEnabled_(c);
    if(!purposeKeys_(command,['record_digest','file_id','payload_sha256']) ||
       ![command.record_digest,command.payload_sha256].every(v=>/^[a-f0-9]{64}$/.test(v)) ||
       !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id))fail();
    const active=receiptReviewSharedPlan_(c);
    if(!active || active.config.native_file_id!==command.file_id || active.payload_sha256!==command.payload_sha256)fail();
    const root=active.root,archive=root.receipt_source_restoration_history?.[command.record_digest],
      record=archive?.record_packed?receiptColumnArchiveUnpack_(archive.record_packed):null,r=record?.registration;
    if(archive?.phase!=='started' || record?.schema!=='receipt-source-restoration-v1' || hash(record)!==command.record_digest ||
       record.native_file_id!==command.file_id || record.review_spreadsheet_id!==c.spreadsheet_id || !r ||
       !/^[a-f0-9]{64}$/.test(r.trigger_evidence_digest || '') || typeof record.approval_reference!=='string' || !record.approval_reference ||
       root.receipt_hosted_v1?.financial_write_enabled!==false || root.receipt_hosted_v1?.stopped!==false || root.receipt_hosted_v1?.enabled!==true)fail();
    const entry=receiptReviewCase_(r.entry),rid=entry.request_id,fence='RECEIPT_REVIEW_RECOVERED:'+rid;
    if(props.getProperty(fence) || entry.hold_reason || !Array.isArray(record.baselines) || record.baselines.length>10 ||
       !receiptIdentityRecord_(root,entry.source))fail();
    if(!record.observed_sources || hash(record.observed_sources)!==record.observations.originals_sha256)fail();
    const baseline=receiptIdentityRecord_(root,entry.source),observation=record.observed_sources[hash(entry.source)];
    if(!observation || observation.baseline_digest!==baseline.digest ||
       !same(receiptIdentityObservation_(observation.owner),observation.owner))fail();
    const pin={baseline_digest:baseline.digest,reader:'receiver-public',metadata:receiptIdentityReceiverMetadata_(observation.owner)},pinKey=hash(entry.source);
    if(REVIEW_IDENTITY_PINS.has(pinKey) && !same(REVIEW_IDENTITY_PINS.get(pinKey),pin))fail();
    REVIEW_IDENTITY_PINS.set(pinKey,pin); // Pin the worker's pre-reservation observation BEFORE any append.
    const restored=JSON.parse(receiptCanonical_(root));delete restored.receipt_source_restoration_history[command.record_digest];
    for(const b of record.baselines) {
      if(!same(receiptIdentityRecord_(root,b.source),b))fail();
      delete restored[REVIEW_IDENTITY_KEY][hash(b.source)];
    }
    // Empty optional namespaces may or may not have existed before. Accept
    // only the exact preimage digest, never drop unrelated data to make it fit.
    const candidates=[restored];
    for(const key of ['receipt_source_restoration_history',REVIEW_IDENTITY_KEY])for(const candidate of [...candidates]) {
      if(candidate[key] && !Object.keys(candidate[key]).length){const copy=JSON.parse(receiptCanonical_(candidate));delete copy[key];candidates.push(copy);}
    }
    if(!/^[a-f0-9]{64}$/.test(record.before_receiver_root_digest || '') ||
       !candidates.some(v=>hash(v)===record.before_receiver_root_digest))fail();
    const state=root.receipt_hosted_v1,request=state.requests[rid];
    if(entry.schema===PURPOSE_SCHEMA) {
      if(entry.kind!=='pdf_accounting' || !same(request,r.before_request) || request?.state!=='draft' || request.phase!=='intake' ||
         request.entry_digest!==hash(entry) || Object.hasOwn(request,'posting'))fail();
    } else if(entry.schema!=='receipt-review-b1' || request || r.before_request!==null || !same(state.records[entry.source.source_id]?.entry,entry))fail();
    if(Object.values(state.requests).some(v=>v.state==='unknown' || v.phase==='registration' && v.state==='started' || Object.hasOwn(v,'posting') && v.posting.phase!=='complete') ||
       Object.values(state.records).some(v=>['ai_started','review_started','writer_started','publishing'].includes(v.state)))fail();
    const ports=receiptReviewPorts_(c),catalog=receiptReviewCatalog_(ports),table=receiptReviewRequests_(ports,catalog.entries);
    if(!same(catalog.entries.find(e=>e.request_id===rid),entry) || table.slice(1).some(row=>row[0]===rid || ['受付済み','検証中','記帳照合中'].includes(row[7])))fail();
    const rows=ports.readUI().filter(row=>row[0]===entry.case_id);
    if(rows.length!==1 || !same(receiptReviewSnapshot_(rows[0],entry),r.snapshot))fail();
    if(receiptColumnActive_())receiptColumnVerifyControls_(SpreadsheetApp.openById(c.spreadsheet_id),ports);
    receiptReviewSourceAtRegistration_(entry.source,c,entry);
    const peers=props.getProperties();delete peers.RECEIPT_REVIEW_SHARED_SOURCES_JSON;
    if(hash(peers)!==record.observations.script_peer_sha256)fail();
    const triggers=ScriptApp.getProjectTriggers();
    if(triggers.length!==1 || triggers[0].getHandlerFunction()!=='receiptReviewEdited' || triggers[0].getTriggerSourceId()!==c.spreadsheet_id ||
       triggers[0].getEventType()!==ScriptApp.EventType.ON_EDIT)fail();
    // The durable native started record exists BEFORE this RPC. This second
    // fence stops a second delivery inside the same ScriptLock, including loss.
    props.setProperty(fence,command.record_digest);
    let phase='capture';
    try {receiptReviewRegister_(rid,ports,value=>{phase=value;});}
    catch(error){receiptReviewFailure_(rid,phase,error);throw error;}
    const after=props.getProperties();delete after.RECEIPT_REVIEW_SHARED_SOURCES_JSON;delete after[fence];
    if(!same(after,peers))fail();
    return {record_digest:command.record_digest,request_id:rid,registered:true,financial_write_count:0,peer_properties_sha256:hash(after)};
  });
}
function receiptHostedInstallSourceBindings(command) {
  return receiptSheetsLocked_(()=>{
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties();
    receiptReviewEnabled_(c);receiptReviewRegisterAllowed_();
    if(!purposeKeys_(command,['action','operation_id','file_id','payload_sha256']) || command.action!=='install' ||
       ![command.operation_id,command.payload_sha256].every(v=>typeof v==='string' && /^[a-f0-9]{64}$/.test(v)) ||
       typeof command.file_id!=='string' || !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) ||
       props.getProperty('RECEIPT_REVIEW_SHARED_SOURCES_JSON'))throw Error('source_binding_installation_invalid');
    let reply;
    try {reply=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});}
    catch(_) {throw Error('review_shared_source_unknown');}
    if(reply.getResponseCode()!==200)throw Error('review_shared_source_unknown');
    const text=reply.getContentText();if(text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_ || receiptSheetsHash_(text)!==command.payload_sha256)throw Error('source_binding_installation_invalid');
    const root=receiptStorageDecodeRoot_(text),plan=root.receipt_shared_source_bindings_v1,
      record=root.receipt_native_source_installation_history?.[command.operation_id];
    if(!plan || !record || record.schema!=='receipt-native-source-operation-v1' || record.phase!=='started' ||
       record.operation_id!==command.operation_id || record.native_file_id!==command.file_id || record.plan_digest!==plan.digest)
      throw Error('source_binding_installation_invalid');
    const pointer={schema:'receipt_shared_source_bindings_v1',native_file_id:command.file_id,digest:plan.digest},
      checked=receiptReviewSharedPlan_(c,pointer);
    if(checked.payload_sha256!==command.payload_sha256)throw Error('source_binding_installation_invalid');
    const peers=receiptReviewSourceOperatorStatus_().peer_properties_sha256;
    props.setProperty('RECEIPT_REVIEW_SHARED_SOURCES_JSON',JSON.stringify(pointer));
    const after=receiptReviewSharedPlan_(c),status=receiptReviewSourceOperatorStatus_();
    if(after.payload_sha256!==command.payload_sha256 || receiptCanonical_(status.pointer)!==receiptCanonical_(pointer) ||
       status.peer_properties_sha256!==peers)throw Error('source_binding_installation_unknown');
    return {schema:'receipt-native-source-operation-v1',operation_id:command.operation_id,pointer,financial_write_count:0};
  });
}
function receiptHostedResult_(r) {
  if(r.state==='結果不明・照合待ち')return r.financial_write_count===null &&
    !Object.prototype.hasOwnProperty.call(r,'exact_readback') && Array.isArray(r.issues) && r.issues.length>0;
  if(r.state==='記帳照合中')return r.financial_write_count===null && !Object.prototype.hasOwnProperty.call(r,'exact_readback') &&
    /^[a-f0-9]{64}$/.test(r.plan_digest) && Array.isArray(r.issues) && r.issues.length===0;
  return r.state==='記帳済み' ? Number.isSafeInteger(r.financial_write_count) && r.financial_write_count>0 &&
    r.exact_readback===true && /^[a-f0-9]{64}$/.test(r.plan_digest) && r.issues.length===0 : r.financial_write_count===0;
}

/** Operator-only OFF reconciliation. The current catalog is a projection;
 * its complete old entries, inputs and native requests must first be archived
 * durably in the EXISTING native store. No UUID/history/financial grant reset.
 */
function receiptHostedReconcileDrafts(command) {
  receiptColumnRequireLegacy_();
  return receiptSheetsLocked_(()=>{
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties();
    const keys=['action','record','file_id','payload_sha256'];
    if(!command || !purposeKeys_(command,keys) || !['apply','finish'].includes(command.action) ||
       c.enabled || props.getProperty(REVIEW_REGISTER_ALLOWED)!=='false' ||
       !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) || !/^[a-f0-9]{64}$/.test(command.payload_sha256))
      throw Error('draft_reconcile_requires_off');
    const record=command.record;
    if(!purposeKeys_(record,['schema','native_sha256','parent_sha256','financial_sha256','financial_metadata_sha256',
       'ui_sha256','sources','changes','confirmed_no_original_edits','evidence_reference']) ||
       record.schema!=='receipt-draft-reconciliation-v1' || record.confirmed_no_original_edits!==true ||
       !Array.isArray(record.changes) || record.changes.length!==2 || !Array.isArray(record.sources) || record.sources.length!==2)
      throw Error('draft_reconcile_record_invalid');
    const key=receiptSheetsHash_(receiptCanonical_(record)),fence='draft_reconcile:'+key;
    if(command.action==='apply' ? !!props.getProperty(REVIEW_STOP) : props.getProperty(REVIEW_STOP)!==fence)
      throw Error('draft_reconcile_stop_changed');
    const response=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(response.getResponseCode()!==200)throw Error('draft_reconcile_archive_unknown');
    const text=response.getContentText();
    if(text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_ || receiptSheetsHash_(text)!==command.payload_sha256)throw Error('draft_reconcile_archive_changed');
    const root=receiptStorageDecodeRoot_(text),archive=root.receipt_draft_reconciliation_history?.[key],state=root.receipt_hosted_v1;
    if(root.manifest?.owner_email!==c.owner_email || root.manifest?.folder_id!==c.folder_id ||
       !archive || receiptCanonical_(archive.record)!==receiptCanonical_(record) ||
       archive.phase!==(command.action==='apply'?'started':'complete') || !state ||
       state.financial_write_enabled!==false || state.stopped!==false || state.enabled!==true ||
       Object.keys(state.records || {}).length!==0)throw Error('draft_reconcile_archive_invalid');
    const ports=receiptReviewPorts_(c),catalog=receiptReviewCatalog_(ports),table=receiptReviewRequests_(ports,catalog.entries),ui=ports.readUI();
    const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),inputs=r=>[...r.slice(0,4),...r.slice(7)];
    const expectedCases=JSON.parse(JSON.stringify(catalog.rows)),expectedUI=JSON.parse(JSON.stringify(ui)),changes=[],ids=new Set();
    for(const change of record.changes) {
      if(!purposeKeys_(change,['before_entry','after_entry','before_ui','validation']))throw Error('draft_reconcile_change_invalid');
      const old=purposeReviewCase_(change.before_entry),e=purposeReviewCase_(change.after_entry),rid=old.request_id;
      if(ids.has(rid))throw Error('draft_reconcile_duplicate');ids.add(rid);
      receiptHostedDraftReplacement_(old,e);
      const cases=catalog.entries.filter(x=>x.request_id===rid),rows=ui.map((r,i)=>({r,i})).filter(x=>x.r[0]===old.case_id);
      const current=command.action==='apply'?old:e;
      if(cases.length!==1 || !same(cases[0],current) || rows.length!==1 || table.slice(1).some(r=>r[0]===rid) ||
         state.requests?.[rid]?.state!==(command.action==='apply'?'started':'draft') ||
         state.requests[rid].phase!=='intake')throw Error('draft_reconcile_not_unregistered');
      if(!same(archive.before_plan?.entries,record.changes.map(x=>x.before_entry)) ||
         !same(archive.before_requests?.[rid],{...state.requests[rid],state:'draft',
           native_ref:old.native_ref,entry_digest:receiptSheetsHash_(receiptCanonical_(old)),snapshot_digest:old.baseline_digest}))
        throw Error('draft_reconcile_preimage_missing');
      if(command.action==='apply' && (state.requests[rid].entry_digest!==receiptSheetsHash_(receiptCanonical_(old)) ||
         !same(state.review_only_plan,archive.before_plan)))throw Error('draft_reconcile_native_changed');
      const expected=[...change.before_ui];expected[81]=current.case_id;
      expected.splice(81,15,...receiptReviewMachine_(current));
      if(expected.length!==112 || !same(inputs(rows[0].r),inputs(expected)) || expected[8]!=='ready:'+rid)
        throw Error('draft_reconcile_input_changed');
      const snap=[...expected];snap[8]='register:'+rid;purposeReviewSnapshot_(snap,current);
      if(command.action==='apply') {
        receiptReviewSourceAtRegistration_(e.source,c);
        const n=catalog.rows.findIndex(r=>r[6]===rid),json=receiptCanonical_(e);
        const stored=[...purposeSourceFields_(e),json,receiptSheetsHash_(json),rid];
        expectedCases[n]=stored;expectedUI[rows[0].i].splice(81,15,...receiptReviewMachine_(e));
        changes.push({tab:REVIEW_CASE_TAB,row:n+1,values:stored},
          {tab:'確認',row:rows[0].i+2,column:81,values:receiptReviewMachine_(e)});
      } else if(state.requests[rid].entry_digest!==receiptSheetsHash_(receiptCanonical_(e)) ||
          !state.review_only_plan.entries.some(x=>same(x,e)) ||
          SpreadsheetApp.openById(c.spreadsheet_id).getSheetByName('確認').getRange(rows[0].i+2,7).getFormula()!==receiptHostedDraftResultFormula_(e))
        throw Error('draft_reconcile_native_changed');
    }
    if(command.action==='finish') {
      props.deleteProperty(REVIEW_STOP);
      return {record_digest:key,verified:true,financial_write_count:0};
    }
    if(!same(ports.readCases(),catalog.rows) || !same(ports.readRequests(),table) || !same(ports.readUI().map(inputs),ui.map(inputs)))
      throw Error('draft_reconcile_concurrent_edit');
    receiptReviewChange_(ports,changes,()=>{
      receiptReviewReadback_(ports.readCases(),expectedCases,'draft_reconcile_catalog_unknown',REVIEW_CASE_TAB);
      receiptReviewReadback_(ports.readRequests(),table,'draft_reconcile_history_changed',RECEIPT_SHEETS_TAB);
      receiptReviewReadback_(ports.readUI().map(inputs),expectedUI.map(inputs),'draft_reconcile_inputs_unknown','確認');
    });
    props.setProperty(REVIEW_STOP,fence);
    const sheet=SpreadsheetApp.openById(c.spreadsheet_id).getSheetByName('確認');
    for(const change of record.changes) {
      const n=ui.findIndex(r=>r[0]===change.after_entry.case_id)+2,formula=receiptHostedDraftResultFormula_(change.after_entry);
      sheet.getRange(n,7).setFormula(formula);
      SpreadsheetApp.flush();
      if(sheet.getRange(n,7).getFormula()!==formula)throw Error('draft_reconcile_result_formula_unknown');
    }
    return {record_digest:key,drafts:2,financial_write_count:0};
  });
}
function receiptHostedDraftResultFormula_(e,at) {
  const base='=SUBSTITUTE('+purposeReviewResultFormula_(e,at).slice(1)+',"existing_receipt_duplicate","既存支出があります。追加記帳せず照合してください")';
  const linked=!!JSON.parse(e.native_snapshot_json).evidence?.verified_existing_payment;
  const validated='=SUBSTITUTE('+base.slice(1)+',"入力を検証済み・未記帳",'+(linked?
    '"登録時の入力を検証済み・既存支出と同一（追加支出なし・未反映）")':'"登録時の入力を検証済み・未記帳")');
  return linked?'=SUBSTITUTE('+validated.slice(1)+',"記帳済み（読戻し確認済み）","既存支出と紐付け済み（追加支出なし・読戻し確認済み）")':validated;
}

function receiptHostedDraftReplacement_(old,e) {
  if(old.kind!=='legacy_manual' || e.kind!=='legacy_manual' || old.hold_reason || e.hold_reason ||
     !sameDraftSource_(old.source,e.source) || !(e.source.version.length>old.source.version.length ||
       e.source.version.length===old.source.version.length && e.source.version>old.source.version))
    throw Error('draft_reconcile_replacement_invalid');
  const expected=JSON.parse(JSON.stringify(old)),a=JSON.parse(old.native_snapshot_json),b=JSON.parse(e.native_snapshot_json);
  if(!a.before || !b.before || a.before.review_rows?.length!==1 || b.before.review_rows?.length!==1 ||
     a.before.review_rows[0].length!==22 || b.before.review_rows[0].length!==22)throw Error('draft_reconcile_proof_invalid');
  const blocked='未反映: レシートは商品別明細の修正・検証が必要です。この操作では総額1行の記帳になるため停止しました';
  if(a.before.review_rows[0][16]!=='' || !['',blocked].includes(b.before.review_rows[0][16]))
    throw Error('draft_reconcile_legacy_result_protected');
  if(!a.evidence.verified_existing_payment && b.evidence.verified_existing_payment) {
    const v=b.evidence.verified_existing_payment,x=v.expense_row,i=v.import_row,oldImport=a.before.import_rows[0];
    if(!purposeKeys_(v,['owner_same_payment','expense_row','import_row','decision_reference']) || v.owner_same_payment!==true ||
       typeof v.decision_reference!=='string' || !v.decision_reference || !Array.isArray(x) || x.length!==13 ||
       !Array.isArray(i) || i.length!==12 || !x[0] || !i[0] || x[12]!=='active' || x[9] ||
       x[10]!==i[0] || i[9]!==x[0] || x[8]!==i[2] || i[2]!=='PayPay' || !i[0].startsWith('paypay:') ||
       x[7]!==i[7] || Number(x[4])!==Number(i[6]) || Number(i[6])!==Number(oldImport[6]))
      throw Error('draft_reconcile_existing_payment_invalid');
    a.evidence.verified_existing_payment=v;
  }
  for(const n of [7,9,16]) {a.before.review_rows[0][n]=b.before.review_rows[0][n];a.evidence.review_row[n]=b.before.review_rows[0][n];}
  a.evidence.current_source.version=e.source.version;a.evidence_digest=receiptSheetsHash_(receiptCanonical_(a.evidence));
  expected.source.version=e.source.version;expected.native_snapshot_json=receiptCanonical_(a);
  expected.native_ref.snapshot_digest=receiptSheetsHash_(expected.native_snapshot_json);
  const base={...expected};delete base.request_id;delete base.baseline_digest;
  expected.baseline_digest=receiptSheetsHash_(receiptCanonical_(base));
  if(receiptCanonical_(expected)!==receiptCanonical_(e))throw Error('draft_reconcile_replacement_changed');
}
function sameDraftSource_(a,b) {
  const x={...a},y={...b};delete x.version;delete y.version;
  return receiptCanonical_(x)===receiptCanonical_(y);
}
function receiptHostedRetryable_(row) {
  if(!['修正が必要','保留'].includes(row[7]))return false;
  const r=JSON.parse(row[8]);
  return r.posting_authority===false && r.financial_write_count===0 && r.issues.length>0 &&
    !r.issues.includes('existing_receipt_duplicate') && !r.exact_readback;
}
/** Explicit owner setup only, after separate connection approval. No new book,
 * credential, trigger or financial permission. Historical Start stays denied.
 */
function receiptHostedStart() {
  return receiptSheetsLocked_(()=>receiptHostedStartCore_());
}
function receiptHostedStartCore_() {
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties();
    if(c.enabled || props.getProperty(REVIEW_STOP))throw Error('review_start_not_ready');
    receiptReviewRegisterAllowed_();
    const triggers=ScriptApp.getProjectTriggers();
    if(triggers.length!==1 || triggers[0].getHandlerFunction()!=='receiptReviewEdited' ||
       triggers[0].getTriggerSourceId()!==c.spreadsheet_id || triggers[0].getEventType()!==ScriptApp.EventType.ON_EDIT)
      throw Error('review_existing_trigger_required');
    const ports=receiptReviewPorts_(c),catalog=receiptReviewCatalog_(ports);
    receiptReviewRequests_(ports,catalog.entries);
    c.enabled=true;props.setProperty('RECEIPT_REVIEW_CONFIG_JSON',JSON.stringify(c));
    if(receiptCanonical_(receiptReviewConfig_())!==receiptCanonical_(c))throw Error('hosted_start_unknown');
    return {state:'受付ON・金融write OFF'};
}
/** Initial metadata-store installation shares the existing durable STOP.
 * Unknown delivery stays fenced here, independently of the financial parent.
 * Finish reads the actual existing Drive state and clears only its own marker.
 */
function receiptHostedBootstrap(command) {
  return receiptSheetsLocked_(()=>{
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties();
    if(!command || !['begin','finish'].includes(command.action) ||
       Object.keys(command).sort().join(',')!==(command.action==='begin'?
         'action,plan_digest,request_id':'action,file_id,payload_sha256,plan_digest,request_id') ||
       typeof command.request_id!=='string' || !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(command.request_id) ||
       typeof command.plan_digest!=='string' || !/^[a-f0-9]{64}$/.test(command.plan_digest) || !c.enabled ||
       props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true')throw Error('hosted_bootstrap_invalid');
    const fence='review_state_install:'+command.request_id+':'+command.plan_digest;
    if(command.action==='begin') {
      receiptReviewEnabled_(c);
      const ports=receiptReviewPorts_(c),catalog=receiptReviewCatalog_(ports);
      const requests=receiptReviewRequests_(ports,catalog.entries);
      if(![112,REVIEW_COLUMN_LAYOUT.width].includes(ports.uiWidth()) ||
         requests.slice(1).some(r=>['受付済み','検証中','記帳照合中','結果不明・照合待ち'].includes(r[7])))
        throw Error('hosted_bootstrap_not_ready');
      props.setProperty(REVIEW_STOP,fence);
      return {request_id:command.request_id,plan_digest:command.plan_digest,financial_write_count:0};
    }
    if(props.getProperty(REVIEW_STOP)!==fence || typeof command.file_id!=='string' ||
       !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) || typeof command.payload_sha256!=='string' ||
       !/^[a-f0-9]{64}$/.test(command.payload_sha256))throw Error('hosted_bootstrap_fence_changed');
    const response=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(response.getResponseCode()!==200)throw Error('hosted_bootstrap_readback_unknown');
    const text=response.getContentText();
    if(text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_ || receiptSheetsHash_(text)!==command.payload_sha256)throw Error('hosted_bootstrap_readback_changed');
    const root=receiptStorageDecodeRoot_(text),state=root.receipt_hosted_v1;
    if(root.manifest?.owner_email!==c.owner_email || !state || state.schema!=='receipt_hosted_v1' ||
       state.enabled!==true || state.financial_write_enabled!==false || state.stopped!==false ||
       !state.records || typeof state.records!=='object' || Array.isArray(state.records) || Object.keys(state.records).length ||
       !state.requests || typeof state.requests!=='object' || Array.isArray(state.requests) || Object.keys(state.requests).length ||
       state.review_only_plan?.schema!=='receipt-hosted-review-only-plan-v1' ||
       !Array.isArray(state.review_only_plan.entries) || state.review_only_plan.entries.length<1 || state.review_only_plan.entries.length>2 ||
       state.review_only_plan.digest!==command.plan_digest ||
       receiptSheetsHash_(receiptCanonical_(state.review_only_plan.entries))!==command.plan_digest ||
       props.getProperty(REVIEW_STOP)!==fence)throw Error('hosted_bootstrap_state_invalid');
    props.deleteProperty(REVIEW_STOP);
    return {state_install_verified:true,financial_write_count:0};
  });
}
/** Operator-only completion of one already-claimed zero-write validation.
 * Preserve its immutable registration and original native attempt in Drive
 * BEFORE effects. No claim, nonce, financial writer or existing STOP release.
 */
function receiptHostedReconcileValidation(command) {
  receiptColumnRequireLegacy_();
  const action='validation_reconcile';receiptHostedTrace_(action,'before_lock');
  const response=receiptSheetsLocked_(()=>{
    receiptHostedTrace_(action,'locked');
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties();
    if(!command || !purposeKeys_(command,['action','record','file_id','payload_sha256']) ||
       !['apply','finish'].includes(command.action) || c.enabled ||
       ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)) ||
       !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) || !/^[a-f0-9]{64}$/.test(command.payload_sha256))
      throw Error('validation_reconcile_requires_off');
    const record=command.record;
    if(!purposeKeys_(record,['schema','failed_run','native_file_id','native_sha256','parent_sha256','financial_sha256',
       'financial_metadata_sha256','ui_sha256','sources','entry','before_request','original_row','claimed_row','result','evidence_reference']) ||
       record.schema!=='receipt-validation-reconciliation-v1' || record.native_file_id!==command.file_id)
      throw Error('validation_reconcile_record_invalid');
    const key=receiptSheetsHash_(receiptCanonical_(record)),fence='validation_reconcile:'+key;
    if(command.action==='apply'?!!props.getProperty(REVIEW_STOP):props.getProperty(REVIEW_STOP)!==fence)
      throw Error('validation_reconcile_stop_changed');
    const reply=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(reply.getResponseCode()!==200)throw Error('validation_reconcile_archive_unknown');
    const text=reply.getContentText();
    if(text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_ || receiptSheetsHash_(text)!==command.payload_sha256)throw Error('validation_reconcile_archive_changed');
    const root=receiptStorageDecodeRoot_(text),archive=root.receipt_validation_reconciliation_history?.[key],state=root.receipt_hosted_v1;
    const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),entry=purposeReviewCase_(record.entry),rid=entry.request_id;
    if(root.manifest?.owner_email!==c.owner_email || root.manifest?.folder_id!==c.folder_id ||
       !archive || !same(archive.record,record) || archive.phase!==(command.action==='apply'?'started':'complete') ||
       !state || state.enabled!==true || state.financial_write_enabled!==false || state.stopped!==false ||
       Object.keys(state.records || {}).length!==0 || entry.kind!=='legacy_manual' || entry.hold_reason ||
       !state.review_only_plan?.entries.some(x=>same(x,entry)) ||
       Object.entries(state.requests || {}).some(([id,r])=>id!==rid && r.state==='started'))
      throw Error('validation_reconcile_native_invalid');
    const old=record.original_row,claimed=record.claimed_row,result=record.result;
    receiptSheetsCheckRow_(old,receiptSheetsHash_,true);receiptSheetsCheckRow_(claimed,receiptSheetsHash_,true);
    const expectedResult={request_id:rid,snapshot_digest:old[6],purpose:entry.purpose,state:'検証済み・未記帳',
      issues:[],posting_authority:false,financial_write_count:0};
    if(!same(result,expectedResult) || !same(old.slice(0,7),claimed.slice(0,7)) ||
       old[7]!=='受付済み' || claimed[7]!=='検証中' || old[0]!==rid ||
       record.before_request.state!=='started' || record.before_request.phase!=='registration' ||
       record.before_request.entry_digest!==receiptSheetsHash_(receiptCanonical_(entry)) ||
       record.before_request.snapshot_digest!==old[6])throw Error('validation_reconcile_binding_invalid');
    purposeResultBinding_(result,entry);const snapshot=JSON.parse(old[5]);purposeSnapshotBinding_(snapshot,entry);
    if(snapshot.inputs.kind!=='一般（非医療）')throw Error('validation_reconcile_manual_general_required');
    const ports=receiptHostedTracedPorts_(receiptReviewPorts_(c),action),catalog=receiptReviewCatalog_(ports),table=receiptReviewRequests_(ports,catalog.entries);
    if(!catalog.entries.some(x=>same(x,entry)))throw Error('validation_reconcile_catalog_changed');
    const matches=table.map((row,index)=>({row,index})).filter(x=>x.row[0]===rid);
    if(matches.length!==1)throw Error('validation_reconcile_request_missing');
    const ui=ports.readUI(),rows=ui.filter(row=>row[0]===entry.case_id);
    if(rows.length!==1 || !same(purposeReviewSnapshot_(rows[0],entry),snapshot))throw Error('validation_reconcile_input_changed');
    if(command.action==='finish') {
      if(state.requests[rid]?.state!=='complete' || !same(state.requests[rid].result,result) ||
         !same(matches[0].row,archive.finished_row))throw Error('validation_reconcile_finish_unknown');
      props.deleteProperty(REVIEW_STOP);
      return {record_digest:key,request_id:rid,verified:true,financial_write_count:0};
    }
    if(!same(state.requests[rid],record.before_request) || !same(matches[0].row,claimed))
      throw Error('validation_reconcile_claim_changed');
    receiptReviewSourceAtRegistration_(entry.source,c);
    const encoded=JSON.stringify(Object.fromEntries(Object.keys(result).sort().map(k=>[k,result[k]]))),tail=[result.state,encoded,new Date().toISOString()];
    const after=[...claimed.slice(0,7),...tail],expected=JSON.parse(JSON.stringify(table));expected[matches[0].index]=after;
    receiptSheetsCheckRow_(after,receiptSheetsHash_,true);
    ports.beforeChange=()=>{
      if(!same(receiptReviewConfig_(),c) || ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)) || props.getProperty(REVIEW_STOP))
        throw Error('validation_reconcile_configuration_changed');
    };
    const inputs=row=>[...row.slice(0,4),...row.slice(7)];
    receiptReviewChange_(ports,[{tab:RECEIPT_SHEETS_TAB,row:matches[0].index+1,column:7,values:tail}],()=>{
      receiptReviewReadback_(ports.readRequests(),expected,'validation_reconcile_result_unknown',RECEIPT_SHEETS_TAB);
      receiptReviewReadback_(ports.readCases(),catalog.rows,'validation_reconcile_catalog_unknown',REVIEW_CASE_TAB);
      receiptReviewReadback_(ports.readUI().map(inputs),ui.map(inputs),'validation_reconcile_inputs_unknown','確認');
    });
    props.setProperty(REVIEW_STOP,fence);
    return {record_digest:key,request_id:rid,row:after,financial_write_count:0};
  });
  receiptHostedTrace_(action,'after_lock');return response;
}
function receiptHostedTrace_(action,phase) {
  if(!['status','lookup','lookup_case','pending','read','intake','claim','writing','finish','rearm','validation_reconcile',
       'manual_begin','manual_finish','manual_display','manual_inspect','column_cutover'].includes(action) ||
     !['before_lock','locked','read_cases','read_cases_done','read_requests','read_requests_done',
       'write','write_done','work_done','after_lock','read_native','read_native_done','read_ui','decorate','verify_ui'].includes(phase))return;
  try {console.info(JSON.stringify({event:'hosted_command_phase',action,phase}));}catch(_) {}
}
function receiptHostedTracedPorts_(ports,action) {
  for(const [method,phase] of [['readCases','read_cases'],['readRequests','read_requests'],['write','write']]) {
    const original=ports[method];
    ports[method]=(...args)=>{
      receiptHostedTrace_(action,phase);
      const value=original(...args);receiptHostedTrace_(action,phase+'_done');return value;
    };
  }
  return ports;
}

/** Same existing owner, same request UUID. No claim or accounting API. */
function receiptHostedPostValidated(command) {
  if(receiptColumnActive_())return receiptHostedPostColumnPDF_(command);
  receiptColumnRequireLegacy_();
  const action='manual_'+command?.action;receiptHostedTrace_(action,'before_lock');
  const answer=receiptSheetsLocked_(()=>{
    receiptHostedTrace_(action,'locked');
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties(),same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b);
    const acceptance=()=>{if(!same(receiptReviewConfig_(),c))throw Error('manual_post_binding_changed');receiptReviewEnabled_(c);receiptReviewRegisterAllowed_();};
    acceptance();
    if(!command || !purposeKeys_(command,['action','request_id','file_id','payload_sha256']) ||
       !['display','inspect','begin','finish'].includes(command.action) || !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) ||
       !/^[a-f0-9]{64}$/.test(command.payload_sha256))throw Error('manual_post_command_invalid');
    receiptHostedTrace_(action,'read_native');
    const response=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(response.getResponseCode()!==200)throw Error('manual_post_native_unknown');
    const text=response.getContentText();
    if(text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_ || receiptSheetsHash_(text)!==command.payload_sha256)throw Error('manual_post_native_changed');
    const root=receiptStorageDecodeRoot_(text),state=root.receipt_hosted_v1,request=state?.requests?.[command.request_id];
    receiptHostedTrace_(action,'read_native_done');
    if(root.manifest?.owner_email!==c.owner_email || root.manifest?.folder_id!==c.folder_id ||
       state?.financial_write_enabled!==false || state.stopped!==false || state.enabled!==true ||
       !state.records || request?.state!=='complete' || request.phase!=='registration')
      throw Error('manual_post_native_invalid');
    const ports=receiptHostedTracedPorts_(receiptReviewPorts_(c),action),catalog=receiptReviewCatalog_(ports),table=receiptReviewRequests_(ports,catalog.entries);
    const entries=catalog.entries.filter(e=>e.request_id===command.request_id),rows=table.filter(r=>r[0]===command.request_id);
    if(entries.length!==1 || rows.length!==1)throw Error('manual_post_request_missing');
    const e=purposeReviewCase_(entries[0]),row=rows[0],snapshot=JSON.parse(row[5]);
    purposeSnapshotBinding_(snapshot,e);
    if(e.kind!=='legacy_manual' || e.hold_reason || snapshot.inputs.kind!=='一般（非医療）' ||
       request.entry_digest!==receiptSheetsHash_(receiptCanonical_(e)) || !same(request.native_ref,e.native_ref) ||
       request.snapshot_digest!==row[6] || !state.review_only_plan?.entries?.some(x=>same(x,e)))throw Error('manual_post_target_changed');
    const ui=ports.readUI(),found=ui.map((r,i)=>({r,i})).filter(x=>x.r[0]===e.case_id);
    if(found.length!==1 || !same(purposeReviewSnapshot_(found[0].r,e),snapshot))throw Error('manual_post_input_changed');
    receiptReviewSourceAtRegistration_(e.source,c);acceptance();
    if(['display','inspect'].includes(command.action)) {
      if(request.posting || row[7]!=='検証済み・未記帳' || !same(JSON.parse(row[8]),request.result))throw Error('manual_display_requires_validated');
      if(command.action==='inspect') {
        receiptHostedManualFormulaCheck_(c,found[0].i+2,[...receiptHostedManualTotalFormulas_(),receiptHostedDraftResultFormula_(e)]);
        if(found[0].r[4]!==snapshot.inputs.amount || found[0].r[5]!==0)throw Error('manual_display_total_unverified');
        return {request_id:e.request_id,verified:true,financial_write_count:0};
      }
      return receiptHostedManualDisplay_(ports,c,e,found[0].i+2,ui,catalog.rows,table);
    }
    receiptHostedManualFormulaCheck_(c,found[0].i+2,[...receiptHostedManualTotalFormulas_(),receiptHostedDraftResultFormula_(e)]);
    if(found[0].r[4]!==snapshot.inputs.amount || found[0].r[5]!==0)throw Error('manual_display_total_unverified');
    const intent=request.posting,plan=intent?.plan,before=intent?.before_row,base={...request};delete base.posting;
    if(intent?.schema!=='receipt-manual-posting-intent-v1' || intent.native_file_id!==command.file_id ||
       !/^[a-f0-9]{64}$/.test(intent.approval_digest || '') || !same(intent.before_request,base) || !same(plan?.manual_entry,e) ||
       !same(plan?.manual_snapshot,snapshot) || plan?.mode!=='receipt-legacy-confirmation-v1' ||
       !same(plan?.source,e.source) || !Array.isArray(before) || before.length!==10 || !same(before.slice(0,7),row.slice(0,7)) ||
       before[7]!=='検証済み・未記帳' || !same(JSON.parse(before[8]),request.result))throw Error('manual_post_intent_invalid');
    const unsigned={...plan};delete unsigned.digest;
    // Retain Python's exact numeric JSON (e.g. quantity 1.0); do not silently
    // normalize it through JavaScript's 1 before verifying its native digest.
    if(typeof intent.plan_json!=='string' || intent.plan_json.length>180000 ||
       plan.digest!==receiptSheetsHash_(intent.plan_json) || !same(JSON.parse(intent.plan_json),unsigned))throw Error('manual_post_plan_changed');
    const owned=state.records[e.source.source_id],expectedPhase=intent.phase==='publishing'?'publishing':'writer_started';
    if(!owned || owned.state!==expectedPhase || owned.manual_posting_request!==e.request_id || owned.active_request!==e.request_id ||
       !same(owned.source,e.source) || !same(owned.entry,e) || !same(owned.parsed,plan.parsed) || !same(owned.native_plan,plan) ||
       Object.values(state.records).some(r=>r.source.source_id!==e.source.source_id && (r.state!=='posted' ||
         state.requests[r.manual_posting_request]?.posting?.phase!=='complete')))throw Error('manual_post_source_owner_changed');
    ports.beforeChange=acceptance;
    ports.afterChange=()=>{
      if(props.getProperty(REVIEW_STOP)!=='outcome_unconfirmed' || !same(receiptReviewConfig_(),c) ||
         props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true')throw Error('manual_post_stop_changed');
    };
    if(command.action==='finish') {
      if(intent.phase!=='publishing' || !same(row,intent.writing_row) || intent.readback?.exact_readback!==true ||
         intent.readback.plan_digest!==plan.digest || intent.result?.plan_digest!==plan.digest ||
         intent.result.financial_write_count!==plan.steps.length || intent.readback.write_count!==plan.steps.length ||
         intent.result.purpose!==e.purpose || intent.result.state!=='記帳済み')throw Error('manual_post_readback_missing');
      const after=receiptReviewCommand_({action:'finish',request_id:e.request_id,before:row,result:intent.result},ports,c,{check:acceptance,acceptance});
      return {row:after,financial_write_count:0};
    }
    if(intent.phase!=='writer_started' || intent.writing_row || !same(row,before))throw Error('manual_post_replay');
    const result={request_id:e.request_id,snapshot_digest:row[6],purpose:e.purpose,state:'記帳照合中',issues:[],
      posting_authority:false,financial_write_count:null,plan_digest:plan.digest};
    purposeResultBinding_(result,e);
    const tail=[result.state,JSON.stringify(Object.fromEntries(Object.keys(result).sort().map(k=>[k,result[k]]))),new Date().toISOString()];
    const after=[...row.slice(0,7),...tail],index=table.findIndex(r=>r[0]===e.request_id);
    receiptSheetsCheckRow_(after,receiptSheetsHash_,true);
    receiptReviewChange_(ports,[{tab:RECEIPT_SHEETS_TAB,row:index+1,column:7,values:tail}],()=>
      receiptReviewReadback_([ports.readRequests()[index]],[after],'manual_post_writing_unknown',RECEIPT_SHEETS_TAB));
    return {row:after,financial_write_count:0};
  });
  receiptHostedTrace_(action,'after_lock');return answer;
}

/** Same owner RPC and request, only a separately fixed native PDF intent.
 * No source bytes, claim, rearm or accounting API. Column identity is read
 * through the existing metadata binding and ScriptLock, never a stored index.
 */
function receiptHostedPostColumnPDF_(command) {
  const action='manual_'+command?.action;receiptHostedTrace_(action,'before_lock');
  const answer=receiptSheetsLocked_(()=>{
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties(),same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b);
    const acceptance=()=>{if(!same(receiptReviewConfig_(),c))throw Error('pdf_post_binding_changed');receiptReviewEnabled_(c);receiptReviewRegisterAllowed_();};
    acceptance();
    if(!purposeKeys_(command,['action','request_id','file_id','payload_sha256']) ||
       !['inspect','begin','finish'].includes(command.action) || !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) ||
       !/^[a-f0-9]{64}$/.test(command.payload_sha256))throw Error('pdf_post_command_invalid');
    receiptHostedTrace_(action,'read_native');
    const reply=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(reply.getResponseCode()!==200)throw Error('pdf_post_native_unknown');
    const text=reply.getContentText();
    if(text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_ || receiptSheetsHash_(text)!==command.payload_sha256)throw Error('pdf_post_native_changed');
    const root=receiptStorageDecodeRoot_(text),state=root.receipt_hosted_v1,request=state?.requests?.[command.request_id];
    receiptHostedTrace_(action,'read_native_done');
    if(root.manifest?.owner_email!==c.owner_email ||
       state?.financial_write_enabled!==false || state.enabled!==true || state.stopped!==false ||
       request?.state!=='complete' || request.phase!=='registration' || request.kind!=='pdf_accounting' ||
       request.result?.state!=='検証済み・未記帳' || request.result.financial_write_count!==0 ||
       request.result.posting_authority!==false || !same(request.result.issues,[]))throw Error('pdf_post_native_invalid');
    const shared=receiptReviewSharedPlan_(c);
    if(!shared || shared.config.native_file_id!==command.file_id || shared.payload_sha256!==command.payload_sha256)
      throw Error('pdf_post_source_binding_changed');
    const ports=receiptHostedTracedPorts_(receiptReviewPorts_(c),action),catalog=receiptReviewCatalog_(ports),table=receiptReviewRequests_(ports,catalog.entries),
      entries=catalog.entries.filter(e=>e.request_id===command.request_id),rows=table.filter(r=>r[0]===command.request_id);
    if(entries.length!==1 || rows.length!==1)throw Error('pdf_post_request_missing');
    const e=purposeReviewCase_(entries[0]),row=rows[0],snapshot=JSON.parse(row[5]);purposeSnapshotBinding_(snapshot,e);
    if(e.kind!=='pdf_accounting' || e.hold_reason || snapshot.inputs.action!=='原本と全商品を確認' ||
       !Number.isSafeInteger(snapshot.inputs.amount) || snapshot.inputs.amount<=0 ||
       request.entry_digest!==receiptSheetsHash_(receiptCanonical_(e)) || !same(request.native_ref,e.native_ref) ||
       request.case_id!==e.case_id || request.snapshot_digest!==row[6])throw Error('pdf_post_target_changed');
    const ui=ports.readUI(),found=ui.map((r,i)=>({r,i})).filter(x=>x.r[0]===e.case_id);
    if(found.length!==1 || !same(purposeReviewSnapshot_(found[0].r,e),snapshot))throw Error('pdf_post_input_changed');
    const ss=SpreadsheetApp.openById(c.spreadsheet_id),grid=receiptColumnRead_(c,ss.getSheetByName('確認'),catalog.entries),
      index=grid.findIndex(r=>r[0]===e.case_id),totals=receiptColumnTotals_(e);
    for(const [logical,expected] of [[4,totals[0]],[5,totals[1]],[6,receiptColumnResult_(e,!!ss.getSheetByName('_receipt_tax_corrections'),!!ss.getSheetByName('_receipt_policy_reviews'))]]) {
      const r=REVIEW_COLUMN_LAYOUT.fields.findIndex(f=>f[1]===logical);
      if(grid.columnCells.get(r+':'+(index+1))?.userEnteredValue?.formulaValue!==expected)throw Error('pdf_post_calculation_changed');
    }
    if(found[0].r[4]!==snapshot.inputs.amount || found[0].r[5]!==0)throw Error('pdf_post_total_unverified');
    if(!receiptReviewSharedSource_(e,c,true))throw Error('pdf_post_source_binding_changed');
    acceptance();
    if(command.action==='inspect') {
      if(request.posting || row[7]!=='検証済み・未記帳' || !same(JSON.parse(row[8]),request.result))throw Error('pdf_post_requires_validated');
      return {request_id:e.request_id,verified:true,financial_write_count:0};
    }
    const intent=request.posting,plan=intent?.plan,before=intent?.before_row,base={...request};delete base.posting;
    if(intent?.schema!=='receipt-pdf-posting-intent-v1' || intent.native_file_id!==command.file_id ||
       !/^[a-f0-9]{64}$/.test(intent.approval_digest || '') || !same(intent.before_request,base) ||
       plan?.schema!=='receipt-pdf-native-plan-v1' || !same(plan.entry,e) || !same(plan.snapshot,snapshot) ||
       !plan.review_binding || !same(Object.fromEntries(Object.entries(plan.review_binding).filter(([k])=>k!=='deployment_id')),
         Object.fromEntries(['script_id','owner_email','spreadsheet_id','folder_id'].map(k=>[k,c[k]]))) ||
       !/^[A-Za-z0-9_-]{10,150}$/.test(plan.review_binding.deployment_id || '') ||
       plan.source_binding_digest!==shared.plan.digest || plan.unit_id!==e.native_ref.key ||
       plan.confirmation?.actor_id!==receiptSheetsHash_(JSON.stringify(c.owner_email)) ||
       !Array.isArray(before) || before.length!==10 || !same(before.slice(0,7),row.slice(0,7)) ||
       before[7]!=='検証済み・未記帳' || !same(JSON.parse(before[8]),request.result))throw Error('pdf_post_intent_invalid');
    const unsigned={...plan};delete unsigned.digest;
    if(typeof intent.plan_json!=='string' || intent.plan_json.length>180000 ||
       plan.digest!==receiptSheetsHash_(intent.plan_json) || !same(JSON.parse(intent.plan_json),unsigned))throw Error('pdf_post_plan_changed');
    const count=plan.native_plan?.item_count;
    if(!Number.isSafeInteger(count) || count<1 || count>REVIEW_COLUMN_LAYOUT.max_items ||
       plan.native_plan.total!==snapshot.inputs.amount)throw Error('pdf_post_budget_changed');
    ports.beforeChange=acceptance;
    ports.afterChange=()=>{if(props.getProperty(REVIEW_STOP)!=='outcome_unconfirmed' || !same(receiptReviewConfig_(),c) ||
      props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true')throw Error('pdf_post_stop_changed');};
    if(command.action==='finish') {
      if(intent.phase!=='publishing' || !same(row,intent.writing_row) || intent.readback?.exact_readback!==true ||
         intent.readback.plan_digest!==plan.digest || intent.readback.native_plan_digest!==plan.native_plan.digest ||
         intent.readback.write_count!==count+2 || intent.result?.financial_write_count!==count+2 ||
         intent.result.plan_digest!==plan.digest || intent.result.native_plan_digest!==plan.native_plan.digest ||
         intent.result.receipt_unit_id!==plan.unit_id || intent.result.purpose!==e.purpose || intent.result.state!=='記帳済み')throw Error('pdf_post_readback_missing');
      const after=receiptReviewCommand_({action:'finish',request_id:e.request_id,before:row,result:intent.result},ports,c,{check:acceptance,acceptance});
      return {row:after,financial_write_count:0};
    }
    if(intent.phase!=='writer_started' || intent.writing_row || !same(row,before))throw Error('pdf_post_replay');
    const result={request_id:e.request_id,snapshot_digest:row[6],purpose:e.purpose,state:'記帳照合中',issues:[],
      posting_authority:false,financial_write_count:null,plan_digest:plan.digest};
    const tail=[result.state,JSON.stringify(Object.fromEntries(Object.keys(result).sort().map(k=>[k,result[k]]))),new Date().toISOString()],
      after=[...row.slice(0,7),...tail],at=table.findIndex(r=>r[0]===e.request_id);
    receiptSheetsCheckRow_(after,receiptSheetsHash_,true);
    receiptReviewChange_(ports,[{tab:RECEIPT_SHEETS_TAB,row:at+1,column:7,values:tail}],()=>
      receiptReviewReadback_([ports.readRequests()[at]],[after],'pdf_post_writing_unknown',RECEIPT_SHEETS_TAB));
    return {row:after,financial_write_count:0};
  });
  receiptHostedTrace_(action,'after_lock');return answer;
}

function receiptHostedPrintedTaxExtra_(at,sum,checks,prefix) {
  const pattern='原本の外税：税抜([1-9][0-9]{0,7})円／税率(8|10)%／税額([1-9][0-9]{0,7})円／税込([1-9][0-9]{0,7})円';
  return 'IFERROR(LET(memo,'+at(8)+',clause,REGEXEXTRACT(memo,"原本の外税[^。\\n]*"),parts,REGEXEXTRACT(clause,"^'+pattern+'$"),'+
    'net,VALUE(INDEX(parts,1,1)),rate,VALUE(INDEX(parts,1,2)),tax,VALUE(INDEX(parts,1,3)),gross,VALUE(INDEX(parts,1,4)),'+
    'IF(AND('+prefix.join(',')+',LEN(memo)-LEN(SUBSTITUTE(memo,"原本の外税",""))=LEN("原本の外税"),'+
    checks.join(',')+',('+sum+')=net,ROUNDDOWN(net*rate/100,0)=tax,net+tax=gross,'+at(102)+'=gross),tax,0)),0)';
}
function receiptHostedManualTotalFormulas_(at=n=>'INDEX('+receiptReviewColumn_(n)+':'+receiptReviewColumn_(n)+',ROW())') {
  const sum=Array.from({length:8},(_,i)=>'IF(AND('+at(10+i*9)+'<>"",'+at(17+i*9)+'="採用"),'+at(12+i*9)+',0)').join('+');
  const checks=[];
  for(let i=0;i<8;i++) {
    const n=10+i*9,a=at(n+2);
    checks.push(at(n)+'<>""','ISNUMBER('+a+')',a+'>0','MOD('+a+',1)=0',at(n+5)+'="商品"',at(n+7)+'="採用"',
      'OR('+at(n+6)+'="",'+at(n+6)+'="指定なし")',at(n+3)+'='+at(13),at(n+4)+'='+at(14));
  }
  const extra=receiptHostedPrintedTaxExtra_(at,sum,checks,[at(111)+'="一般（非医療）"',at(97)+'="税別"']);
  return ['='+sum+'+'+extra,'='+at(102)+'-'+at(5)];
}

function receiptHostedManualDisplay_(ports,c,e,number,ui,cases,requests) {
  const props=PropertiesService.getScriptProperties(),fence='manual_display:'+receiptSheetsHash_(receiptCanonical_(e));
  const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),inputs=r=>[...r.slice(0,4),...r.slice(7)];
  const formulas=[...receiptHostedManualTotalFormulas_(),receiptHostedDraftResultFormula_(e)],ss=SpreadsheetApp.openById(c.spreadsheet_id),sheet=ss.getSheetByName('確認');
  if(!same(ports.readCases(),cases) || !same(ports.readRequests(),requests) || !same(ports.readUI().map(inputs),ui.map(inputs)))throw Error('manual_display_changed');
  props.setProperty(REVIEW_STOP,fence);
  for(let i=0;i<3;i++)sheet.getRange(number,5+i).setFormula(formulas[i]);
  SpreadsheetApp.flush();
  receiptHostedManualFormulaCheck_(c,number,formulas);
  if(!same(ports.readCases(),cases) || !same(ports.readRequests(),requests) ||
     !same(ports.readUI().map(inputs),ui.map(inputs)) || props.getProperty(REVIEW_STOP)!==fence ||
     !same(receiptReviewConfig_(),c) || props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true')throw Error('manual_display_readback_changed');
  props.deleteProperty(REVIEW_STOP);
  return {request_id:e.request_id,verified:true,financial_write_count:0};
}
function receiptHostedManualFormulaCheck_(c,number,formulas) {
  const range="'確認'!E"+number+':G'+number;
  const response=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+'?ranges='+encodeURIComponent(range)+
    '&fields='+encodeURIComponent('spreadsheetId,sheets(data(startRow,startColumn,rowData(values(userEnteredValue))))'),
    {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
  if(response.getResponseCode()!==200)throw Error('manual_display_readback_unknown');
  const body=JSON.parse(response.getContentText()),actual=body.sheets?.[0]?.data?.[0]?.rowData?.[0]?.values?.map(v=>v.userEnteredValue?.formulaValue);
  const data=body.sheets?.[0]?.data?.[0];
  if(body.spreadsheetId!==c.spreadsheet_id || data?.startRow!==number-1 || data?.startColumn!==4 ||
     receiptCanonical_(actual)!==receiptCanonical_(formulas))throw Error('manual_display_formula_changed');
}
function receiptHostedBackend(command) {
  const action=command?.action;
  receiptHostedTrace_(action,'before_lock');
  const response=receiptSheetsLocked_(()=>{
    receiptHostedTrace_(action,'locked');
    const c=receiptReviewConfig_(); // Effective owner + exact Script/book binding.
    if(!command || !['status','lookup','lookup_case','pending','read','intake','claim','writing','finish','rearm'].includes(command.action))
      throw Error('hosted_command_forbidden');
    const allowed={status:['action'],lookup:['action','source_id','sha256'],pending:['action'],
      lookup_case:['action','case_id','request_id'],
      read:['action','request_id'],intake:['action','entry','row'],claim:['action','request_id','before'],
      writing:['action','request_id','before','result'],
      finish:['action','request_id','before','result'],rearm:['action','request_id','before','entry']};
    if(Object.keys(command).sort().join(',')!==allowed[command.action].sort().join(','))throw Error('hosted_command_shape');
    const readOnly=['status','pending'].includes(command.action);
    const acceptance=()=>{
      if(receiptCanonical_(receiptReviewConfig_())!==receiptCanonical_(c))throw Error('hosted_binding_changed');
      receiptReviewEnabled_(c);if(!readOnly)receiptReviewRegisterAllowed_();
    };
    // STOP/authentication failure denies even a pending-list response. There
    // is no fallback to the historical private GitHub-variable PAT gate.
    acceptance();
    const ports=receiptReviewPorts_(c);
    ports.beforeChange=()=>{acceptance();receiptReviewRegisterAllowed_();};
    receiptHostedTracedPorts_(ports,action);
    if(command.action==='status') {
      const status=receiptReviewCommand_(command,ports,c,{check:acceptance,acceptance});
      return {...status,binding:{script_id:c.script_id,owner_email:c.owner_email,
        spreadsheet_id:c.spreadsheet_id,folder_id:c.folder_id}};
    }
    if(command.action==='rearm')return receiptHostedRearm_(command,ports,c,acceptance);
    const value=receiptReviewCommand_(command,ports,c,{check:acceptance,acceptance});
    receiptHostedTrace_(action,'work_done');return value;
  });
  receiptHostedTrace_(action,'after_lock');return response;
}
function receiptHostedRearm_(command,ports,c,acceptance) {
  const catalog=receiptReviewCatalog_(ports),table=receiptReviewRequests_(ports,catalog.entries);
  const old=catalog.entries.find(e=>e.request_id===command.request_id),e=receiptReviewCase_(command.entry);
  const finished=table.filter(r=>r[0]===command.request_id);
  if(!old || finished.length!==1 || !receiptHostedRetryable_(finished[0]) ||
     receiptCanonical_(finished[0])!==receiptCanonical_(command.before) || e.request_id===old.request_id ||
     catalog.entries.slice().reverse().find(x=>x.case_id===old.case_id)!==old ||
     catalog.entries.some(x=>x.request_id===e.request_id) ||
     receiptCanonical_({...old,request_id:e.request_id})!==receiptCanonical_(e))throw Error('hosted_rearm_binding');
  const ui=ports.readUI(),matches=ui.map((r,i)=>({r,i})).filter(x=>x.r[0]===e.case_id);
  if(matches.length!==1 || receiptCanonical_(matches[0].r.slice(81,96))!==receiptCanonical_(receiptReviewMachine_(old)) ||
     matches[0].r[8]!=='register:'+old.request_id || catalog.rows.length>=1000)throw Error('hosted_rearm_ui_changed');
  if(e.source)receiptReviewSourceAtRegistration_(e.source,c,e);acceptance();
  const text=receiptCanonical_(e),stored=[...purposeSourceFields_(e),text,receiptSheetsHash_(text),e.request_id];
  const number=matches[0].i+2,previous=matches[0].r;
  receiptReviewChange_(ports,[{tab:REVIEW_CASE_TAB,row:catalog.rows.length+1,values:stored},
    {tab:'確認',row:number,column:8,values:['ready:'+e.request_id]},
    {tab:'確認',row:number,column:93,values:[e.request_id]}],()=>{
      receiptReviewReadback_(ports.readCases(),[...catalog.rows,stored],'hosted_rearm_unknown',REVIEW_CASE_TAB);
      receiptReviewReadback_(ports.readRequests(),table,'hosted_history_changed',RECEIPT_SHEETS_TAB);
      const actual=ports.readUI().filter(r=>r[0]===e.case_id);
      const expected=[...previous];expected[8]='ready:'+e.request_id;expected[93]=e.request_id;
      // Formula outputs E:G may recalculate. Every draft/note/machine cell is
      // independently bound; no row regeneration or clearing owner inputs.
      const evidence=r=>[...r.slice(0,4),...r.slice(7)];
      if(actual.length!==1 || receiptCanonical_(evidence(actual[0]))!==receiptCanonical_(evidence(expected)))
        throw Error('hosted_rearm_draft_changed');
    });
  // Refresh only the existing register checkbox validation, preserving drafts.
  const ss=SpreadsheetApp.openById(c.spreadsheet_id),sheet=ss.getSheetByName('確認');
  PropertiesService.getScriptProperties().setProperty(REVIEW_STOP,'rearm_decoration_unconfirmed');
  if(receiptColumnActive_())receiptColumnDecorate_(ss,number,e,ports);
  else sheet.getRange(number,9).setDataValidation(SpreadsheetApp.newDataValidation()
      .requireCheckbox('register:'+e.request_id,'ready:'+e.request_id).setAllowInvalid(false).build());
  PropertiesService.getScriptProperties().deleteProperty(REVIEW_STOP);
  return e.schema===PURPOSE_SCHEMA?{case_id:e.case_id,request_id:e.request_id,previous_request_id:old.request_id,
    entry_digest:receiptSheetsHash_(text),verified:true}:{request_id:e.request_id,previous_request_id:old.request_id};
}
