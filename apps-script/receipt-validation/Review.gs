/** PR-B: same one-tab ordinary-cell UI, immutable catalog and request ledger.
 * Load with Code.gs and Sheets.gs. No web app, financial writer, AI or Drive write.
 * Backend uses the Apps Script execution API with approved owner OAuth; no SA key.
 * All cooperating writers use this script lock, including backend claim/finish.
 */
const REVIEW_CASE_HEADERS=['case_id','source_id','source_version','source_sha256','case_json','case_digest','request_id'];
const REVIEW_CASE_TAB='_receipt_cases';
const REVIEW_WIDTH=98, REVIEW_MACHINE=81, REVIEW_LIMIT=8;
const REVIEW_STOP='RECEIPT_REVIEW_STOPPED';
const REVIEW_REGISTER_ALLOWED='RECEIPT_REVIEW_REGISTER_ENABLED';
const REVIEW_APPROVAL_METHOD='register_all_displayed_v1';
const REVIEW_APPROVAL_EVIDENCE='登録による表示内容の一括承認（原本の目視確認・本人認証を証明しない）';
const REVIEW_IDENTITY_KEY='receipt_source_identity_baselines_v1';
// ScriptApp is a DIFFERENT OAuth client from the owner API credential. Only
// the backend's two existing clients compare their own app-private properties.
const REVIEW_IDENTITY_FIELDS='id,mimeType,parents,version,trashed,size,sha256Checksum,headRevisionId,owners(emailAddress),permissions,properties,inheritedPermissionsDisabled';
const REVIEW_IDENTITY_PINS=new Map();
const REVIEW_FAILURE_CODES=['review_source_identity_changed','review_shared_source_binding_changed','review_shared_source_unknown','review_source_unknown',
  'review_source_changed','review_source_mismatch','review_editor_unverified','review_editor_not_authorized','review_book_mismatch',
  'review_layout_controls_unconfirmed','review_replay_or_duplicate','review_capture_changed','review_readback_unknown','review_capacity','registration_failed'];
const REVIEW_FAILURE_STAGES=['lock','configuration','editor','controls','capture','source','append','decoration','unknown'];

function receiptReviewConfig_() {
  const c=JSON.parse(PropertiesService.getScriptProperties().getProperty('RECEIPT_REVIEW_CONFIG_JSON') || 'null');
  if(!c || Object.keys(c).sort().join(',')!=='enabled,folder_id,owner_email,repository,script_id,spreadsheet_id' ||
     typeof c.enabled!=='boolean' || !c.owner_email || Session.getEffectiveUser().getEmail()!==c.owner_email ||
     c.script_id!==ScriptApp.getScriptId() || c.repository!=='tmoriuchi1401-source/kakeibo-ai' ||
     ![c.spreadsheet_id,c.folder_id].every(x=>typeof x==='string' && /^[A-Za-z0-9_-]{10,150}$/.test(x)) ||
     c.spreadsheet_id===c.folder_id) throw Error('review_configuration_invalid');
  return c;
}
function receiptReviewEnabled_(c) {
  if(!c.enabled || PropertiesService.getScriptProperties().getProperty(REVIEW_STOP)) throw Error('review_disabled_or_unknown');
}
function receiptReviewRegisterAllowed_() {
  const props=PropertiesService.getScriptProperties();
  if(props.getProperty(REVIEW_STOP))throw Error('review_disabled_or_unknown');
  if(props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true')throw Error('review_registration_disabled');
}
function receiptReviewRegistrationEnable() {
  return receiptSheetsLocked_(()=>receiptReviewRegistrationEnableCore_());
}
function receiptReviewRegistrationEnableCore_(preservePresentation=false) {
    if(typeof preservePresentation!=='boolean')throw Error('review_registration_argument_invalid');
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties();
    if(props.getProperty(REVIEW_STOP) || props.getProperty(REVIEW_REGISTER_ALLOWED)==='true')
      throw Error('review_registration_not_ready');
    const triggers=ScriptApp.getProjectTriggers();
    if(triggers.length!==1 || triggers[0].getHandlerFunction()!=='receiptReviewEdited' ||
       triggers[0].getTriggerSourceId()!==c.spreadsheet_id || triggers[0].getEventType()!==ScriptApp.EventType.ON_EDIT)
      throw Error('review_existing_trigger_required');
    const ports=receiptReviewPorts_(c),catalog=receiptReviewCatalog_(ports);
    receiptReviewRequests_(ports,catalog.entries);
    // An evidence-bound capacity maintenance has already independently
    // verified the retained typography/controls. Ordinary enabling retains
    // the existing cosmetic repair behavior.
    if(!preservePresentation) {
      receiptColumnRepairNativePresentation_(c,ports,catalog.entries);
      receiptColumnRepairGeneralPayment_(c,ports,catalog.entries);
    }
    props.setProperty(REVIEW_REGISTER_ALLOWED,'true');
    return {registration_enabled:true,financial_write_count:0};
}
function receiptReviewRegistrationDisable() {
  return receiptSheetsLocked_(()=>receiptReviewRegistrationDisableCore_());
}
function receiptReviewRegistrationDisableCore_() {
    receiptReviewConfig_();
    PropertiesService.getScriptProperties().deleteProperty(REVIEW_REGISTER_ALLOWED);
    return {registration_enabled:false,financial_write_count:0};
}
function receiptReviewRegistrationStatus(requestId,verifySource) {
  return receiptSheetsLocked_(()=>{
    if(typeof verifySource!=='boolean')throw Error('review_status_argument_invalid');
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties();
    const ports=receiptReviewPorts_(c),entries=receiptReviewCatalog_(ports).entries;
    const requests=receiptReviewRequests_(ports,entries).slice(1);
    const entry=entries.find(x=>x.request_id===requestId);
    if(!entry)throw Error('review_request_missing');
    if(verifySource && entry.source)receiptReviewSourceAtRegistration_(entry.source,c,entry,true);
    let failure=null;
    try {const d=JSON.parse(props.getProperty('RECEIPT_REVIEW_REGISTRATION_FAILURE:'+requestId) || 'null');
      if(d && REVIEW_FAILURE_CODES.includes(d.code) && REVIEW_FAILURE_STAGES.includes(d.stage) &&
         /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(d.at))failure={stage:d.stage,code:d.code,at:d.at};}catch(_){}
    return {...(failure && !requests.some(r=>r[0]===requestId)?{registration_failure:failure}:{}),registration_enabled:props.getProperty(REVIEW_REGISTER_ALLOWED)==='true',
      backend_enabled:c.enabled,stopped:!!props.getProperty(REVIEW_STOP),
      target_request_count:requests.filter(x=>x[0]===requestId).length,
      source_verified:verifySource && !!entry.source,financial_write_count:0};
  });
}
function receiptReviewStart() {
  return receiptSheetsLocked_(()=>{
    const props=PropertiesService.getScriptProperties(),c=receiptReviewConfig_();
    if(c.enabled || props.getProperty(REVIEW_STOP))throw Error('review_start_not_ready');
    const triggers=ScriptApp.getProjectTriggers();
    if(triggers.length!==1 || triggers[0].getHandlerFunction()!=='receiptReviewEdited' ||
       triggers[0].getTriggerSourceId()!==c.spreadsheet_id || triggers[0].getEventType()!==ScriptApp.EventType.ON_EDIT)
      throw Error('review_existing_trigger_required');
    const ports=receiptReviewPorts_(c),catalog=receiptReviewCatalog_(ports);
    receiptReviewRequests_(ports,catalog.entries);
    receiptSheetsAcceptance_(c,props);
    c.enabled=true;props.setProperty('RECEIPT_REVIEW_CONFIG_JSON',JSON.stringify(c));
    return {state:'受付ON・金融write OFF'};
  });
}
function receiptReviewStop() {
  return receiptSheetsLocked_(()=>receiptReviewStopCore_());
}
function receiptReviewStopCore_() {
    const props=PropertiesService.getScriptProperties(),c=receiptReviewConfig_();
    c.enabled=false;props.setProperty('RECEIPT_REVIEW_CONFIG_JSON',JSON.stringify(c));
    props.deleteProperty('RECEIPT_GITHUB_TOKEN');
    return {state:'受付OFF・金融write OFF'}; // Keep requests, drafts and uncertainty latch.
}
function receiptReviewSource_(s) {
  receiptSheetsSource_(s,true);
  if(!/^[1-9][0-9]*$/.test(s.version || '')) throw Error('source_version_required');
}
function receiptReviewCase_(e) {
  if(e?.schema==='receipt-review-purpose-v1')return purposeReviewCase_(e);
  if(!e || Object.keys(e).sort().join(',')!==
      'baseline_digest,candidate_rows,case_id,categories,import_row,request_id,rules,schema,slots,source' ||
     e.schema!=='receipt-review-b1' || e.case_id!=='receipt:'+e.source.source_id ||
     !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(e.request_id) ||
     !Array.isArray(e.slots) || e.slots.length!==8 || new Set(e.slots).size!==8 ||
     !Array.isArray(e.candidate_rows) || !e.candidate_rows.length || e.candidate_rows.length>300 ||
     !Array.isArray(e.categories) || !e.categories.length ||
     e.categories.some(x=>!Array.isArray(x) || x.length!==2 || x.some(v=>typeof v!=='string' || !v)) ||
     !Array.isArray(e.rules) || e.rules.some(x=>!Array.isArray(x) || x.length!==18) ||
     !Array.isArray(e.import_row) || e.import_row.length!==12 || e.import_row[0]!==e.case_id ||
     e.import_row[2]!=='receipt' || e.import_row[3]!==e.source.source_id ||
     !Number.isSafeInteger(e.import_row[6]) || e.import_row[6]<=0 || e.import_row[6]>99999999 ||
     !/^[a-f0-9]{64}$/.test(e.import_row[10])) throw Error('case_evidence_invalid');
  receiptReviewSource_(e.source);
  const original={...e};delete original.baseline_digest;delete original.request_id;
  if(receiptSheetsHash_(receiptCanonical_(original))!==e.baseline_digest) throw Error('case_binding_invalid');
  e.candidate_rows.forEach((r,i)=>{
    if(r.length!==11 || r[0]!==e.case_id+':'+String(i+1).padStart(3,'0') || r[1]!==e.case_id ||
       r[2]!==e.import_row[10] || r[3]!==i+1 || r[10]!==e.import_row[6] ||
       !Number.isSafeInteger(r[6]) || !r[4] || typeof r[5]!=='number') throw Error('case_candidate_mismatch');
  });
  const slots=e.candidate_rows.slice(0,8).map(r=>r[0]);
  for(let i=slots.length;i<8;i++)slots.push('new:'+receiptSheetsHash_(receiptCanonical_([e.case_id,i])).slice(0,24));
  if(receiptCanonical_(slots)!==receiptCanonical_(e.slots))throw Error('case_slot_mismatch');
  return e;
}
function receiptReviewMachine_(e) {
  if(e.schema==='receipt-review-purpose-v1')return purposeReviewMachine_(e);
  return [e.case_id,e.source.source_id,e.source.version,e.source.sha256,...e.slots,e.request_id,'1',e.baseline_digest];
}
function receiptReviewOriginals_(e) {
  return e.candidate_rows.map(r=>({item_id:r[0],name:r[4],quantity:r[5],amount:r[6],category:[r[7],r[8]],
    kind:r[6]<0?'discount':/外税|消費税|税額/.test(r[4])?'tax':'product',target_item_id:''}));
}
function receiptReviewSnapshot_(row,e) {
  receiptReviewCase_(e);
  if(e.schema==='receipt-review-purpose-v1')return purposeReviewSnapshot_(row,e);
  const expanded=row.length===receiptColumnLayout_().width,capacity=expanded?receiptColumnLayout_().max_items:REVIEW_LIMIT;
  const flat=receiptColumnItems_(row);
  const payment=expanded?row[103]:'';
  if(payment!=='' && (typeof payment!=='string' || !payment.trim() || payment.length>200 ||
     payment.trim().startsWith('=') || /[\r\n]/.test(payment)))throw Error('payment_method_invalid');
  if(expanded){row=row.slice(0,112);row[103]='';}
  if(row.length===112)row=purposeExtendGeneral_(row).slice(0,98);
  const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b);
  if(row.length!==98 || row[0]!==e.case_id || row[1]!=='一般' ||
     row[2]!=='https://drive.google.com/file/d/'+e.source.source_id+'/view' || row[3]!==e.import_row[6] ||
     !same(row.slice(81,96),receiptReviewMachine_(e)) || row[8]!=='register:'+e.request_id ||
     typeof row[7]!=='string' || row[7].length>2000) throw Error('row_binding_invalid');
  const originals=receiptReviewOriginals_(e),items=[];
  if(originals.length>capacity)throw Error('capacity_exceeded');
  const binding=receiptSheetsHash_(receiptCanonical_([e.case_id,e.source]));
  const slots=receiptColumnKeys_(e,capacity);
  for(let i=0;i<capacity;i++) {
    let [name,quantity,amount,major,minor,kind,target,mode,confirmed]=flat.slice(9*i,9*i+9);
    const key=slots[i],old=originals.find(x=>x.item_id===key),blank=v=>v==='' || v===null;
    if(!old && blank(name) && blank(quantity) && blank(amount)) {
      if(!blank(major) || !blank(minor) || ![null,'','商品'].includes(kind) ||
         ![null,'','指定なし'].includes(target) || ![null,'','採用'].includes(mode))throw Error('empty_addition_invalid');
      name='';quantity='';amount='';major='';minor='';kind='商品';target='';mode='採用';confirmed=false;
    } else confirmed=true; // Registration approves used slots, never empty ones.
    if(!['商品','外税','値引き'].includes(kind) || ![null,'','指定なし',...Array.from({length:capacity},(_,j)=>'商品'+(j+1))].includes(target))
      throw Error('item_controls_invalid');
    if(name)quantity=receiptQuantity_(quantity);
    items.push({_item_id:key,_binding:binding,name,quantity,amount,category:major || minor?[major,minor]:null,
      kind:{'商品':'product','外税':'tax','値引き':'discount'}[kind],
      target:target && target.startsWith('商品')?Number(target.slice(2)):'',mode,confirmed});
  }
  const total=items.filter(x=>x.name && x.mode==='採用').reduce((s,x)=>s+x.amount,0);
  if(!Number.isSafeInteger(total) || row[4]!==total || row[5]!==row[3]-total)throw Error('display_total_mismatch');
  if(!['税込','税別','不明'].includes(row[96]))throw Error('total_controls_invalid');
  const draft={case_id:e.case_id,source:e.source,items};
  const categories=e.categories.map(x=>x.slice());
  for(const item of items)if(item.category && item.category.every(x=>typeof x==='string' && x) &&
    !categories.some(x=>same(x,item.category)))categories.push(item.category);
  const converted=receiptSnapshot_({draft,original_items:originals,categories,context_digest:e.baseline_digest},receiptSheetsHash_);
  for(const op of converted.operations) {
    op.evidence=REVIEW_APPROVAL_EVIDENCE;
    if(op.action==='edit' && 'name' in op.changes)
      op.changes.category=items.find(i=>i._item_id===op.item_id).category;
  }
  const inputs={items,receipt_total:row[3],tax_mode:row[96],total_confirmed:true,note:row[7],
    approval_method:REVIEW_APPROVAL_METHOD};
  if(payment)inputs.payment_method=payment;
  return {schema:e.schema,case_id:e.case_id,source:e.source,baseline_digest:e.baseline_digest,
    input_version:receiptSheetsHash_(receiptCanonical_(inputs)),inputs,operations:converted.operations};
}

function receiptReviewWriteRequest_(x,ss) {
  const sheet=ss.getSheetByName(x.tab);
  if(!sheet || x.row<2 || x.row>1000)throw Error('review_range_invalid');
  return {updateCells:{range:{sheetId:sheet.getSheetId(),startRowIndex:x.row-1,endRowIndex:x.row,
    startColumnIndex:x.column || 0,endColumnIndex:(x.column || 0)+x.values.length},
    rows:[{values:x.values.map(v=>({userEnteredValue:receiptColumnLiteral_(v)}))}],fields:'userEnteredValue'}};
}
function receiptReviewSendRequests_(requests,c) {
  const reply=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+':batchUpdate',
    {method:'post',contentType:'application/json',followRedirects:false,muteHttpExceptions:true,
     headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()},payload:JSON.stringify({requests})});
  if(reply.getResponseCode()!==200)throw Error(receiptReviewBatchDiagnostic_(reply,requests));
}
function receiptReviewBatchDiagnostic_(reply,requests) {
  // Never return Google's message: it may contain cell contents or links.
  // This is diagnostic only. A rejection still keeps the caller's UNKNOWN/STOP.
  const statuses=['INVALID_ARGUMENT','UNAUTHENTICATED','PERMISSION_DENIED','NOT_FOUND','ALREADY_EXISTS','RESOURCE_EXHAUSTED','FAILED_PRECONDITION','ABORTED','OUT_OF_RANGE','UNIMPLEMENTED','INTERNAL','UNAVAILABLE','DATA_LOSS','DEADLINE_EXCEEDED'];
  const kinds=['repeatCell','updateCells','createDeveloperMetadata','deleteDeveloperMetadata','updateProtectedRange','updateSheetProperties','updateDimensionProperties','updateBorders','addDimensionGroup','updateDimensionGroup','deleteDimensionGroup','insertDimension','appendDimension','setDataValidation'];
  let status='UNKNOWN',index=-1,kind='unknown';
  try {
    const error=JSON.parse(reply.getContentText()).error;
    if(statuses.includes(error?.status))status=error.status;
    const match=typeof error?.message==='string' && /^Invalid requests\[(\d{1,5})\]\.([A-Za-z]{1,50}):/.exec(error.message);
    if(match && kinds.includes(match[2]) && Number(match[1])<requests.length && Object.prototype.hasOwnProperty.call(requests[Number(match[1])],match[2])) {
      index=Number(match[1]);kind=match[2];
    }
  } catch(_) {} // Non-JSON responses provide no business-safe error detail.
  const code=reply.getResponseCode(),http=Number.isInteger(code) && code>=300 && code<=599?code:0;
  return 'review_write_unknown|http='+http+'|request='+index+'|kind='+kind+'|status='+status;
}
function receiptReviewReadDiagnostic_(reply) {
  // Never publish Google's message, ranges or values.
  const statuses=['INVALID_ARGUMENT','UNAUTHENTICATED','PERMISSION_DENIED','NOT_FOUND','RESOURCE_EXHAUSTED','FAILED_PRECONDITION','ABORTED','OUT_OF_RANGE','INTERNAL','UNAVAILABLE','DATA_LOSS','DEADLINE_EXCEEDED'];
  let status='UNKNOWN';try {const s=JSON.parse(reply.getContentText()).error?.status;if(statuses.includes(s))status=s;}catch(_) {}
  const code=reply.getResponseCode(),http=Number.isInteger(code) && code>=300 && code<=599?code:0;
  return 'review_read_unknown|http='+http+'|status='+status;
}
function receiptReviewPorts_(c) {
  const ss=SpreadsheetApp.openById(c.spreadsheet_id);
  function read(name,width,headers) {
    // Never verify a REST write through SpreadsheetApp's execution-local cache.
    // Fetch effective typed values and bounds independently, without retry.
    const range="'"+name.replace(/'/g,"''")+"'!A1:"+receiptReviewColumn_(width)+'1000';
    const fields='spreadsheetId,sheets(properties(title,gridProperties(rowCount,columnCount)),data(startRow,startColumn,rowData(values(effectiveValue))))';
    const reply=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+
      '?ranges='+encodeURIComponent(range)+'&fields='+encodeURIComponent(fields),
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(reply.getResponseCode()!==200)throw Error(receiptReviewReadDiagnostic_(reply));
    const body=JSON.parse(reply.getContentText()),s=body.sheets?.[0],g=s?.properties?.gridProperties;
    if(body.spreadsheetId!==c.spreadsheet_id || body.sheets?.length!==1 || s.properties.title!==name ||
       !Number.isInteger(g?.rowCount) || g.rowCount<1 || g.rowCount>1000 || g.columnCount<width ||
       s.data?.length!==1 || (s.data[0].startRow || 0)!==0 || (s.data[0].startColumn || 0)!==0)
      throw Error('review_table_invalid');
    const raw=s.data[0].rowData || [];
    if(raw.length>g.rowCount)throw Error('review_table_invalid');
    const rows=raw.map(row=>{
      const cells=row.values || [];
      if(cells.length>width)throw Error('review_table_invalid');
      return Array.from({length:width},(_,i)=>{
        const value=cells[i]?.effectiveValue || {},keys=Object.keys(value);
        if(!keys.length)return '';
        if(keys.length!==1 || !['stringValue','numberValue','boolValue'].includes(keys[0]) ||
           typeof value[keys[0]]!==({stringValue:'string',numberValue:'number',boolValue:'boolean'})[keys[0]])
          throw Error('review_cell_invalid');
        return value[keys[0]];
      });
    });
    while(rows.length>1 && rows[rows.length-1].every(v=>v===''))rows.pop();
    if(!rows.length)rows.push(Array(width).fill(''));
    if(headers && receiptCanonical_(rows[0])!==receiptCanonical_(headers))throw Error('review_header_invalid');
    return rows;
  }
  const ports={
    readCases:()=>read(REVIEW_CASE_TAB,7,REVIEW_CASE_HEADERS),
    readRequests:()=>read(RECEIPT_SHEETS_TAB,10,RECEIPT_SHEETS_HEADERS),
    readTax:()=>read('_receipt_tax_corrections',8,REVIEW_TAX_HEADERS),
    readTaxIfPresent:()=>ss.getSheetByName('_receipt_tax_corrections')?read('_receipt_tax_corrections',8,REVIEW_TAX_HEADERS):[REVIEW_TAX_HEADERS],
    readPolicy:()=>read(REVIEW_POLICY_TAB,7,REVIEW_POLICY_HEADERS),
    uiWidth:()=>{
      const width=ss.getSheetByName('確認').getMaxColumns();
      if(![98,112].includes(width))throw Error('review_ui_width_invalid');
      return width;
    },
    readUI:()=>{
      const width=ss.getSheetByName('確認').getMaxColumns();
      if(![98,112].includes(width))throw Error('review_ui_width_invalid');
      const rows=read('確認',width).slice(1);
      if(rows.some(r=>r[0]==='_layout '+receiptColumnLayout_().schema))throw Error('review_layout_unbound');
      return rows;
    },
    decorate:(number,e)=>receiptReviewDecorate_(ss,number,e),
    // One batch, one attempt. stringValue prevents names/notes becoming formulas.
    write:changes=>{
      receiptReviewSendRequests_(changes.map(x=>receiptReviewWriteRequest_(x,ss)),c);
    }
  };
  return receiptColumnActive_()?receiptColumnPorts_(c,ports,ss):ports;
}
function receiptReviewCatalog_(ports) {
  const rows=ports.readCases(),seen=[new Set(),new Set(),new Set(),new Set()],entries=[];
  for(const r of rows.slice(1)) {
    const e=receiptReviewCase_(JSON.parse(r[4]));
    if(receiptCanonical_(e)!==r[4] || receiptSheetsHash_(r[4])!==r[5] ||
       receiptCanonical_(r.slice(0,4))!==receiptCanonical_(purposeSourceFields_(e)) ||
       r[6]!==e.request_id)throw Error('catalog_binding_invalid');
    const previous=entries.slice().reverse().find(x=>x.case_id===e.case_id);
    if(previous) {
      if(receiptCanonical_({...previous,request_id:e.request_id})!==receiptCanonical_(e))throw Error('catalog_revision_changed');
    } else if(entries.some(x=>purposeCaseConflict_(x,e)))throw Error('catalog_duplicate');
    if(seen[3].has(e.request_id))throw Error('catalog_duplicate');seen[3].add(e.request_id);
    entries.push(e);
  }
  return {rows,entries};
}
function receiptReviewRequests_(ports,entries) {
  const rows=ports.readRequests(),seen=[new Set(),new Set(),new Set(),new Set()];
  for(let i=0;i<entries.length;i++) {
    const previous=entries.slice(0,i).reverse().find(e=>e.case_id===entries[i].case_id);
    if(previous) {
      const history=rows.slice(1).filter(r=>r[0]===previous.request_id);
      if(history.length!==1 || !receiptHostedRetryable_(history[0]))throw Error('catalog_revision_history_missing');
    }
  }
  for(const r of rows.slice(1)) {
    receiptSheetsCheckRow_(r,receiptSheetsHash_,true);
    if(seen[0].has(r[0]))throw Error('request_duplicate');seen[0].add(r[0]);
    const current=entries.find(e=>e.request_id===r[0]);
    const previous=rows.slice(1,rows.indexOf(r)).filter(x=>{
      const old=entries.find(e=>e.request_id===x[0]);return old && current && purposeCaseConflict_(old,current);
    });
    if(previous.some(x=>!receiptHostedRetryable_(x)))throw Error('request_duplicate');
    const e=entries.find(x=>x.request_id===r[0]),s=JSON.parse(r[5]);
    if(!e || s.case_id!==e.case_id || !s.inputs || s.baseline_digest!==e.baseline_digest ||
       receiptCanonical_(s.source)!==receiptCanonical_(e.source) ||
       receiptSheetsHash_(receiptCanonical_(s.inputs))!==s.input_version)throw Error('request_binding_invalid');
    if(e.schema===PURPOSE_SCHEMA) {
      purposeSnapshotBinding_(s,e);
      if(r[8])purposeResultBinding_(JSON.parse(r[8]),e);
    }
  }
  return rows;
}
function receiptReviewSharedPlan_(c,override=null) {
  const raw=PropertiesService.getScriptProperties().getProperty('RECEIPT_REVIEW_SHARED_SOURCES_JSON');
  if(!raw && !override)return null;
  const config=override || JSON.parse(raw);
  if(!purposeKeys_(config,['schema','native_file_id','digest']) || config.schema!=='receipt_shared_source_bindings_v1' ||
     !/^[A-Za-z0-9_-]{10,150}$/.test(config.native_file_id || '') || !/^[a-f0-9]{64}$/.test(config.digest || ''))
    throw Error('review_shared_source_binding_changed');
  let reply;
  try {reply=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+config.native_file_id+'?alt=media',
    {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});}
  catch(_) {throw Error('review_shared_source_unknown');}
  if(reply.getResponseCode()!==200)throw Error('review_shared_source_unknown');
  const text=reply.getContentText();if(text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_)throw Error('review_shared_source_binding_changed');
  const root=receiptStorageDecodeRoot_(text),state=root.receipt_hosted_v1,plan=root.receipt_shared_source_bindings_v1;
  const owned=plan?.owned_bindings || [],keys=['schema','actor_email','service_account_email','bindings','digest'];
  if(plan && Object.prototype.hasOwnProperty.call(plan,'owned_bindings'))keys.push('owned_bindings');
  if(root.schema!=='receipt-reimport-v1' || root.manifest?.owner_email!==c.owner_email || !state ||
     state.schema!=='receipt_hosted_v1' || state.enabled!==true || state.stopped!==false || typeof state.financial_write_enabled!=='boolean' ||
     !purposeKeys_(plan,keys) || plan.schema!==config.schema ||
     plan.actor_email!==c.owner_email || !plan.service_account_email || plan.service_account_email===c.owner_email ||
     !Array.isArray(plan.bindings) || plan.bindings.length!==5 || !Array.isArray(owned) ||
     Object.prototype.hasOwnProperty.call(plan,'owned_bindings') && owned.length!==4 || plan.digest!==config.digest ||
     receiptSheetsHash_(receiptCanonical_(Object.fromEntries(Object.entries(plan).filter(([k])=>k!=='digest'))))!==plan.digest ||
     new Set([...plan.bindings,...owned].map(b=>b.metadata?.id)).size!==5+owned.length)throw Error('review_shared_source_binding_changed');
  const references=new Set();
  [...plan.bindings,...owned].forEach((b,index)=>{
    const m=receiptReviewSharedMetadata_(b.metadata),own=index>=5,same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b);
    if(!purposeKeys_(b,['metadata','native_refs','evidence_digest']) || !same(m,b.metadata) ||
       !/^[a-f0-9]{64}$/.test(b.evidence_digest) ||
       (own?m.owners[0].emailAddress!==c.owner_email:m.owners[0].emailAddress===c.owner_email || m.mimeType!=='application/pdf') ||
       ![[c.owner_email,own?'owner':'writer'],[plan.service_account_email,'writer']].every(([mail,role])=>m.permissions.some(p=>p.emailAddress===mail && p.role===role)) ||
       !Array.isArray(b.native_refs) || !b.native_refs.length || b.native_refs.length>128)throw Error('review_shared_source_binding_changed');
    b.native_refs.forEach(r=>{
      const key=receiptCanonical_([r.namespace,r.key]);
      if(!purposeKeys_(r,['namespace','key','snapshot_digest','source_digest']) || !['receipt_confirmation','pdf_registry'].includes(r.namespace) ||
         own && r.namespace!=='receipt_confirmation' || typeof r.key!=='string' || !r.key || r.key.length>500 ||
         ![r.snapshot_digest,r.source_digest].every(v=>/^[a-f0-9]{64}$/.test(v)) || references.has(key))throw Error('review_shared_source_binding_changed');
      references.add(key);
    });
  });
  return {root,plan,config,payload_sha256:receiptSheetsHash_(text)};
}
function receiptReviewSourceOperatorStatus_() {
  const props=PropertiesService.getScriptProperties(),raw=props.getProperty('RECEIPT_REVIEW_SHARED_SOURCES_JSON'),peers=props.getProperties();
  delete peers.RECEIPT_REVIEW_SHARED_SOURCES_JSON;
  return {schema:'receipt-native-source-operation-v1',pointer:raw?JSON.parse(raw):null,
    peer_properties_sha256:receiptSheetsHash_(receiptCanonical_(peers))};
}
function receiptReviewSharedMetadata_(m) {
  const fail=()=>{throw Error('review_shared_source_binding_changed');};
  if(!m || !['application/pdf','image/png','image/jpeg','image/heic','image/heif'].includes(m.mimeType) || m.trashed!==false || !/^[A-Za-z0-9_-]{10,150}$/.test(m.id || '') ||
     !/^[1-9][0-9]*$/.test(m.version || '') || !/^[a-f0-9]{64}$/.test(m.sha256Checksum || '') ||
     !/^[1-9][0-9]*$/.test(m.size || '') || Number(m.size)>50*1024*1024 ||
     !Array.isArray(m.parents) || m.parents.length!==1 || !/^[A-Za-z0-9_-]{10,150}$/.test(m.parents[0]) ||
     !Array.isArray(m.owners) || m.owners.length!==1 || !purposeKeys_(m.owners[0],['emailAddress']) ||
     !Array.isArray(m.permissions) || m.permissions.length<2 || m.permissions.length>20)fail();
  const permissions=m.permissions.map(p=>{
    if(p.type!=='user' || p.deleted===true || !['owner','writer','reader'].includes(p.role) ||
       typeof p.emailAddress!=='string' || !/^[^@\s]+@[^@\s]+$/.test(p.emailAddress))fail();
    return {type:'user',emailAddress:p.emailAddress,role:p.role};
  }).sort((a,b)=>a.emailAddress<b.emailAddress?-1:a.emailAddress>b.emailAddress?1:0);
  if(new Set(permissions.map(p=>p.emailAddress)).size!==permissions.length ||
     receiptCanonical_(permissions.filter(p=>p.role==='owner').map(p=>p.emailAddress))!==receiptCanonical_([m.owners[0].emailAddress]))fail();
  return {id:m.id,mimeType:m.mimeType,parents:m.parents,version:m.version,trashed:false,size:m.size,
    sha256Checksum:m.sha256Checksum,owners:m.owners,permissions};
}
function receiptIdentityObservation_(m) {
  const fail=()=>{throw Error('review_source_identity_changed');};
  const old=receiptReviewSharedMetadata_(m);
  if(typeof m.headRevisionId!=='string' || !m.headRevisionId || m.headRevisionId.length>200)fail();
  const security=['id','type','emailAddress','domain','role','deleted','allowFileDiscovery','expirationTime','pendingOwner','permissionDetails','teamDrivePermissionDetails','view','inheritedPermissionsDisabled'];
  if(m.permissions.some(p=>typeof p.id!=='string' || !p.id || p.id.length>200 || (p.pendingOwner ?? false)!==false || Object.hasOwn(p,'expirationTime') ||
       Object.keys(p).some(k=>![...security,'kind','displayName','photoLink'].includes(k))) ||
     new Set(m.permissions.map(p=>p.id)).size!==m.permissions.length)fail();
  const permissions=m.permissions.map(p=>Object.fromEntries(Object.entries(p).filter(([k])=>security.includes(k))))
    .sort((a,b)=>a.emailAddress<b.emailAddress?-1:a.emailAddress>b.emailAddress?1:0);
  const result={...old,permissions,headRevisionId:m.headRevisionId};
  const inherited=m.inheritedPermissionsDisabled ?? false;if(typeof inherited!=='boolean')fail();result.inheritedPermissionsDisabled=inherited;
  for(const k of ['properties','appProperties']) {
    const v=m[k] || {};
    if(typeof v!=='object' || Array.isArray(v) || Object.entries(v).some(([a,b])=>typeof a!=='string' || typeof b!=='string'))fail();
    result[k]=v;
  }
  return result;
}
function receiptIdentityRecord_(root,source) {
  const records={...(root[REVIEW_IDENTITY_KEY] || {})},same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),
    hash=v=>receiptSheetsHash_(receiptCanonical_(v)),without=v=>Object.fromEntries(Object.entries(v).filter(([k])=>k!=='version'));
  const fail=()=>{throw Error('review_source_identity_changed');};
  if(root[REVIEW_IDENTITY_KEY] && (typeof root[REVIEW_IDENTITY_KEY]!=='object' || Array.isArray(root[REVIEW_IDENTITY_KEY])))fail();
  for(const hosted of Object.values(root.receipt_hosted_v1?.records || {}))if(Object.hasOwn(hosted,'source_identity')) {
    const r=hosted.source_identity,key=hash(r?.source);
    if(!same(r?.source,hosted.source) || Object.hasOwn(records,key))fail();records[key]=r;
  }
  for(const [key,r] of Object.entries(records)) {
    if(!purposeKeys_(r,['schema','source','legacy_metadata','owner','service_account','approval_reference','evidence_digest','digest']) ||
       r.schema!=='receipt-source-identity-v1' || key!==hash(r.source) || r.digest!==hash(Object.fromEntries(Object.entries(r).filter(([k])=>k!=='digest'))) ||
       typeof r.approval_reference!=='string' || !r.approval_reference || r.approval_reference.length>1000 || !/^[a-f0-9]{64}$/.test(r.evidence_digest) ||
       !['normal','unknown','medical'].includes(r.source?.classification))fail();
    const old=receiptReviewSharedMetadata_(r.legacy_metadata),owner=receiptIdentityObservation_(r.owner),sa=receiptIdentityObservation_(r.service_account);
    if(!same(old,r.legacy_metadata) || !same(owner,r.owner) || !same(sa,r.service_account) ||
       !same(without(receiptReviewSharedMetadata_(owner)),without(old)) ||
       !same(Object.fromEntries(Object.entries(owner).filter(([k])=>k!=='appProperties')),Object.fromEntries(Object.entries(sa).filter(([k])=>k!=='appProperties'))) ||
       !receiptIdentityVersionAtLeast_(owner.version,old.version) || r.source.source_id!==old.id || r.source.version!==old.version ||
       r.source.sha256!==old.sha256Checksum || r.source.mime_type!==old.mimeType)fail();
  }
  const found=records[hash(source)];if(found && !same(found.source,source))fail();return found || null;
}
function receiptIdentityVersionAtLeast_(a,b) {return a.length>b.length || a.length===b.length && a>=b;}
function receiptIdentityReceiverMetadata_(m) {const result=receiptIdentityObservation_(m);delete result.appProperties;return result;}
function receiptIdentityVerify_(record,read) {
  const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),without=v=>Object.fromEntries(Object.entries(v).filter(([k])=>k!=='version'));
  const first=receiptIdentityReceiverMetadata_(read()),second=receiptIdentityReceiverMetadata_(read());
  const proof={baseline_digest:record.digest,reader:'receiver-public',metadata:first},key=receiptSheetsHash_(receiptCanonical_(record.source));
  if(!same(first,second) || !same(without(first),without(receiptIdentityReceiverMetadata_(record.owner))) || !receiptIdentityVersionAtLeast_(first.version,record.owner.version) ||
     REVIEW_IDENTITY_PINS.has(key) && !same(REVIEW_IDENTITY_PINS.get(key),proof))throw Error('review_source_identity_changed');
  REVIEW_IDENTITY_PINS.set(key,proof);return proof;
}
function receiptPDFPreparedSourceReference_(e) {
  const snapshot=JSON.parse(e.native_snapshot_json),view=snapshot.items_view;
  if(view?.schema!=='native-pdf-unit-items-view-v3')return e.native_ref;
  const old=snapshot.source_predecessor,same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),
    core=['page_key','page','unit_id','unit_digest','items_view','items_hold'];
  if(e.kind!=='pdf_accounting' || e.native_ref.namespace!=='pdf_registry' || e.native_ref.key!==snapshot.unit_id ||
     !purposeKeys_(old,core) || ![core.concat(['source_predecessor']),core.concat(['source_predecessor','items_capacity'])].some(keys=>purposeKeys_(snapshot,keys)) ||
     old.items_view!==null || old.items_hold!=='native_pdf_existing_confirmation_hold' || snapshot.items_hold!=='' ||
     ['page_key','page','unit_id','unit_digest'].some(k=>!same(old[k],snapshot[k])) ||
     ![40,100].includes(view.capacity) || (snapshot.items_capacity || 40)!==view.capacity ||
     view.unit_id!==snapshot.unit_id || view.unit_digest!==snapshot.unit_digest)throw Error('review_shared_source_binding_changed');
  return {...e.native_ref,snapshot_digest:receiptSheetsHash_(receiptCanonical_(old))};
}
function receiptReviewSharedSource_(e,c,observeOnly) {
  if(e?.schema!==PURPOSE_SCHEMA || !['medical','intake','pdf_structure','pdf_metadata','pdf_accounting'].includes(e.kind))return false;
  const observed=receiptReviewSharedPlan_(c);if(!observed)return false;
  const all=p=>[...p.bindings,...(p.owned_bindings || [])];
  const source=e.source,b=all(observed.plan).find(b=>b.metadata?.id===source?.source_id);
  if(!b)return false;
  const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b);
  const snapshot=JSON.parse(e.native_snapshot_json),native=snapshot.source || snapshot.page?.source,
    reference=receiptPDFPreparedSourceReference_(e);
  const verify=(current)=>{
    const binding=all(current.plan).find(b=>b.metadata?.id===source.source_id),request=current.root.receipt_hosted_v1.requests?.[e.request_id];
    const own=(current.plan.owned_bindings || []).some(x=>same(x,b));
    const complete=observeOnly && request?.state==='complete' && request.phase==='registration' &&
      request.result?.request_id===e.request_id && request.result.purpose===e.purpose &&
      request.result.posting_authority===false && request.result.financial_write_count===0 &&
      request.result.snapshot_digest===request.snapshot_digest && /^[a-f0-9]{64}$/.test(request.snapshot_digest);
    const automatic=observeOnly==='automatic' && e.kind==='pdf_accounting' && !e.hold_reason &&
      request?.state==='started' && request.phase==='automatic' &&
      request.automatic?.schema==='receipt-normal-candidate-intent-v1' && request.automatic.phase==='claim_started' &&
      same(request.automatic.entry,e) && request.automatic.before_request?.state==='draft' &&
      request.automatic.before_request.phase==='intake' && request.automatic.before_request.entry_digest===request.entry_digest &&
      same(request.automatic.before_request.native_ref,e.native_ref) && request.automatic.before_request.snapshot_digest===e.baseline_digest &&
      request.snapshot_digest===receiptSheetsHash_(receiptCanonical_(request.automatic.snapshot));
    if(automatic)receiptAutomaticSnapshotBinding_(request.automatic.snapshot,e);
    if(!binding || !same(binding,b) || !Array.isArray(binding.native_refs) || !binding.native_refs.some(r=>
       r.namespace===reference.namespace && r.key===reference.key && r.snapshot_digest===reference.snapshot_digest &&
       r.source_digest===receiptSheetsHash_(receiptCanonical_(native))) ||
       !request || request.schema!=='receipt-native-review-request-v1' || !(complete || automatic ||
         ['started','draft'].includes(request.state) && request.phase==='intake') ||
       request.case_id!==e.case_id || !same(request.native_ref,e.native_ref) ||
       request.entry_digest!==receiptSheetsHash_(receiptCanonical_(e)) || !complete && !automatic && request.snapshot_digest!==e.baseline_digest ||
       (own?b.metadata.owners[0].emailAddress!==c.owner_email:b.metadata.owners[0].emailAddress===c.owner_email) ||
       ![[c.owner_email,own?'owner':'writer'],[current.plan.service_account_email,'writer']].every(([mail,role])=>b.metadata.permissions.some(p=>p.emailAddress===mail && p.role===role)) ||
       e.kind==='medical' && (!own || snapshot.kind!=='medical' || source.classification!=='medical') ||
       source.version!==b.metadata.version || source.sha256!==b.metadata.sha256Checksum || source.mime_type!==b.metadata.mimeType ||
       (native?.source_id || native?.source_file_id)!==source.source_id ||
       (native?.sha256 || native?.source_content_hash)!==source.sha256)throw Error('review_shared_source_binding_changed');
  };
  verify(observed);
  const read=()=>{
    const fields=REVIEW_IDENTITY_FIELDS;
    let reply;
    try {reply=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+source.source_id+'?fields='+encodeURIComponent(fields),
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});}
    catch(_) {throw Error('review_shared_source_unknown');}
    if(reply.getResponseCode()!==200)throw Error('review_shared_source_unknown');
    return JSON.parse(reply.getContentText());
  };
  const identity=receiptIdentityRecord_(observed.root,source);
  if(identity) {
    if(!same(identity.legacy_metadata,b.metadata))throw Error('review_source_identity_changed');
    receiptIdentityVerify_(identity,read);
  } else if(!same(receiptReviewSharedMetadata_(read()),b.metadata) || !same(receiptReviewSharedMetadata_(read()),b.metadata))throw Error('review_shared_source_binding_changed');
  const fresh=receiptReviewSharedPlan_(c);verify(fresh);
  if(!same(receiptIdentityRecord_(fresh.root,source),identity))throw Error('review_source_identity_changed');return true;
}
/** Read-only historical scope. No plan retirement, receiver change or grant. */
function receiptReviewNormalScopeRecord_(root,c,phase='complete',binding='after_binding') {
  const history=root.receipt_normal_scope_history,same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),hash=v=>receiptSheetsHash_(receiptCanonical_(v));
  const fail=()=>{throw Error('review_historical_scope_changed');};
  if(!history || Array.isArray(history) || Object.keys(history).length!==1)fail();
  const [key]=Object.keys(history),record=history[key],config=record?.config,before=config?.before_binding,after=config?.after_binding;
  const configKeys=['schema','approval_reference','manifest_digest','legacy_plan_digest','legacy_requests_digest','before_binding','after_binding',
    'native_file_id','owner_quiescence_confirmed','evidence'];
  if(config && Object.hasOwn(config,'storage_migration'))configKeys.push('storage_migration');
  if(!purposeKeys_(record,['phase','config','legacy_plan','legacy_requests_packed','readback','before_observation_digest','before_script_peers_digest']) ||
     !['started','switched','verified','complete'].includes(phase) || record.phase!==phase ||
     !purposeKeys_(config,configKeys) ||
     config.schema!=='receipt-normal-scope-v1' || hash(config)!==key || typeof config.approval_reference!=='string' ||
     !config.approval_reference.length || config.approval_reference.length>1000 ||
     !/^[A-Za-z0-9_-]{10,150}$/.test(config.native_file_id || '') || config.owner_quiescence_confirmed!==true ||
     !purposeKeys_(config.evidence,['catalog_digest','requests_digest','ui_inputs_digest','native_peers_digest']) ||
     ![record.before_observation_digest,record.before_script_peers_digest,...Object.values(config.evidence)].every(v=>typeof v==='string' && /^[a-f0-9]{64}$/.test(v)) ||
     ![before,after].every(b=>purposeKeys_(b,['script_id','deployment_id','owner_email','spreadsheet_id','folder_id'])) ||
     !['script_id','deployment_id','spreadsheet_id','folder_id'].every(k=>typeof before[k]==='string' && /^[A-Za-z0-9_-]{10,150}$/.test(before[k])) ||
     typeof after.folder_id!=='string' || !/^[A-Za-z0-9_-]{10,150}$/.test(after.folder_id) || before.folder_id===after.folder_id ||
     !same({...before,folder_id:after.folder_id},after) || !['before_binding','after_binding'].includes(binding) ||
     !['script_id','owner_email','spreadsheet_id','folder_id'].every(k=>config[binding][k]===c[k]) || before.folder_id!==root.manifest.folder_id ||
     before.spreadsheet_id===root.manifest.spreadsheet_id || config.manifest_digest!==hash(root.manifest))fail();
  if(Object.hasOwn(config,'storage_migration')) {
    const storage=config.storage_migration,marker=root.receipt_hosted_storage;
    if(!purposeKeys_(storage,['schema','before_native_sha256','approval_reference']) || storage.schema!=='receipt-hosted-store-v2' ||
       !/^[a-f0-9]{64}$/.test(storage.before_native_sha256 || '') || typeof storage.approval_reference!=='string' ||
       !storage.approval_reference.length || storage.approval_reference.length>1000 ||
       !(!Object.hasOwn(root,'receipt_hosted_storage') && phase==='started') &&
         !(purposeKeys_(marker,['schema']) && marker.schema===storage.schema))fail();
  }
  const plan=record.legacy_plan;
  if(!purposeKeys_(plan,['schema','entries','digest']) || plan.schema!=='receipt-hosted-review-only-plan-v1' ||
     !Array.isArray(plan.entries) || plan.entries.length<1 || plan.entries.length>2 || plan.digest!==hash(plan.entries) ||
     config.legacy_plan_digest!==plan.digest || (phase==='started'?!same(root.receipt_hosted_v1.review_only_plan,plan):
       Object.prototype.hasOwnProperty.call(root.receipt_hosted_v1,'review_only_plan')))fail();
  const requests=Object.fromEntries(plan.entries.map(e=>[e.request_id,root.receipt_hosted_v1.requests?.[e.request_id]]));
  const archive=receiptColumnArchiveUnpack_(record.legacy_requests_packed);
  if(!purposeKeys_(archive,['requests_json']) || typeof archive.requests_json!=='string' ||
     receiptSheetsHash_(archive.requests_json)!==config.legacy_requests_digest)fail();
  const archived=JSON.parse(archive.requests_json);
  if(!archived || Array.isArray(archived) || !same(Object.keys(archived).sort(),Object.keys(requests).sort()))fail();
  const bases=Object.fromEntries(Object.entries(requests).map(([rid,r])=>[rid,
    !Object.prototype.hasOwnProperty.call(archived[rid],'posting')?Object.fromEntries(Object.entries(r || {}).filter(([k])=>k!=='posting')):r]));
  if(!same(archived,bases))fail();
  const expected={binding:after,legacy_requests_digest:config.legacy_requests_digest,legacy_plan_digest:plan.digest,
    observations_digest:record.before_observation_digest,script_peers_digest:record.before_script_peers_digest,verified:true,financial_write_count:0};
  if(Object.hasOwn(config,'storage_migration'))expected.storage_format=config.storage_migration.schema;
  if(Object.values(requests).some(r=>!r) || !same(record.readback,['verified','complete'].includes(phase)?expected:null))fail();
  const seen=[new Set(),new Set(),new Set(),new Set()];
  for(const old of plan.entries) {
    receiptReviewCase_(old);
    if(old.kind!=='legacy_manual' || old.hold_reason)fail();
    [old.case_id,old.source.sha256,old.request_id,old.source.source_id].forEach((v,i)=>{if(seen[i].has(v))fail();seen[i].add(v);});
    const r=requests[old.request_id];
    if(!r || r.schema!=='receipt-native-review-request-v1' || r.state!=='complete' || r.phase!=='registration' ||
       r.kind!==old.kind || r.purpose!==old.purpose || r.case_id!==old.case_id || !same(r.native_ref,old.native_ref) ||
       r.entry_digest!==hash(old) || !/^[a-f0-9]{64}$/.test(r.snapshot_digest) ||
       r.result?.request_id!==old.request_id ||
       r.result.purpose!==old.purpose || r.result.snapshot_digest!==r.snapshot_digest || r.result.posting_authority!==false ||
       r.result.financial_write_count!==0)fail();
    if(Object.prototype.hasOwnProperty.call(r,'posting')) {
      const p=r.posting;
      if(!p || Array.isArray(p))fail();
      const base=Object.fromEntries(Object.entries(r).filter(([k])=>k!=='posting')),unsigned={...p.plan};delete unsigned.digest;
      if(p.schema!=='receipt-manual-posting-intent-v1' || !['writer_started','publishing','complete'].includes(p.phase) ||
         p.native_file_id!==config.native_file_id || !/^[a-f0-9]{64}$/.test(p.approval_digest || '') || !same(p.before_request,base) ||
         !same(p.plan?.manual_entry,old) || !same(p.plan?.source,old.source) || typeof p.plan_json!=='string' || p.plan_json.length>180000 ||
         receiptSheetsHash_(p.plan_json)!==p.plan.digest || !same(JSON.parse(p.plan_json),unsigned))fail();
    }
  }
  return record;
}
function receiptReviewHistoricalFolder_(entry,c) {
  if(entry?.kind!=='legacy_manual')return c.folder_id;
  const observed=receiptReviewSharedPlan_(c);
  if(!observed || !Object.prototype.hasOwnProperty.call(observed.root,'receipt_normal_scope_history'))return c.folder_id;
  const record=receiptReviewNormalScopeRecord_(observed.root,c),plan=record.legacy_plan;
  const matches=plan.entries.filter(old=>old.case_id===entry.case_id || old.source.source_id===entry.source.source_id || old.source.sha256===entry.source.sha256);
  if(!matches.length)return c.folder_id;
  if(matches.length!==1 || receiptCanonical_(matches[0])!==receiptCanonical_(entry))throw Error('review_historical_scope_changed');
  return record.config.before_binding.folder_id;
}
function receiptNormalScopeStatus_() {
  const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties(),peers=props.getProperties();
  for(const key of ['RECEIPT_REVIEW_CONFIG_JSON',REVIEW_REGISTER_ALLOWED,REVIEW_STOP])delete peers[key];
  return {binding:Object.fromEntries(['script_id','owner_email','spreadsheet_id','folder_id'].map(k=>[k,c[k]])),
    backend_enabled:c.enabled,registration_enabled:props.getProperty(REVIEW_REGISTER_ALLOWED)==='true',stopped:!!props.getProperty(REVIEW_STOP),
    script_peers_digest:receiptSheetsHash_(receiptCanonical_(peers)),native_storage_reader:'receipt-hosted-store-v2',financial_write_count:0};
}
function receiptHostedNormalScopeStatus() {return receiptSheetsLocked_(()=>receiptNormalScopeStatus_());}
/** Fixed metadata-only maintenance in the existing owner/ScriptLock. Never retry. */
function receiptHostedNormalScope(command) {
  return receiptSheetsLocked_(()=>{
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties(),same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),hash=v=>receiptSheetsHash_(receiptCanonical_(v));
    if(!purposeKeys_(command,['action','record_digest','file_id','payload_sha256']) || !['pause','apply','resume'].includes(command.action) ||
       !/^[a-f0-9]{64}$/.test(command.record_digest || '') || !/^[a-f0-9]{64}$/.test(command.payload_sha256 || '') ||
       !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id || ''))throw Error('normal_scope_command_invalid');
    const shared=receiptReviewSharedPlan_(c),action=command.action,fence='normal_scope:'+command.record_digest;
    if(!receiptColumnActive_() || !shared || shared.config.native_file_id!==command.file_id || shared.payload_sha256!==command.payload_sha256)throw Error('normal_scope_native_changed');
    const record=receiptReviewNormalScopeRecord_(shared.root,c,{pause:'started',apply:'switched',resume:'verified'}[action],action==='resume'?'after_binding':'before_binding'),config=record.config;
    if(action==='pause' && Object.hasOwn(config,'storage_migration') && Object.hasOwn(shared.root,'receipt_hosted_storage'))throw Error('normal_scope_fence_changed');
    if(hash(config)!==command.record_digest || config.native_file_id!==command.file_id || shared.root.receipt_hosted_v1.financial_write_enabled!==false ||
       record.before_script_peers_digest!==receiptNormalScopeStatus_().script_peers_digest ||
       (action==='pause'? !c.enabled || props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true' || !!props.getProperty(REVIEW_STOP):
        c.enabled || props.getProperty(REVIEW_REGISTER_ALLOWED)==='true' || props.getProperty(REVIEW_STOP)!==fence))throw Error('normal_scope_fence_changed');
    const ports=receiptReviewPorts_(c),catalog=receiptReviewCatalog_(ports),requests=receiptReviewRequests_(ports,catalog.entries),ui=ports.readUI();
    if(hash(catalog.rows)!==config.evidence.catalog_digest || hash(requests)!==config.evidence.requests_digest ||
       hash(ui.map(r=>r.filter((_,i)=>![4,5,6].includes(i))))!==config.evidence.ui_inputs_digest ||
       requests.slice(1).some(r=>['受付済み','検証中','記帳照合中','結果不明・照合待ち'].includes(r[7])) ||
       Object.values(shared.root.receipt_hosted_v1.requests || {}).some(r=>r.state==='started' || r.posting && r.posting.phase!=='complete'))throw Error('normal_scope_input_changed');
    const triggers=ScriptApp.getProjectTriggers();
    if(triggers.length!==1 || triggers[0].getHandlerFunction()!=='receiptReviewEdited' || triggers[0].getTriggerSourceId()!==c.spreadsheet_id ||
       triggers[0].getEventType()!==ScriptApp.EventType.ON_EDIT)throw Error('review_existing_trigger_required');
    if(action==='pause') {
      props.setProperty(REVIEW_STOP,fence);props.deleteProperty(REVIEW_REGISTER_ALLOWED);c.enabled=false;
      props.setProperty('RECEIPT_REVIEW_CONFIG_JSON',JSON.stringify(c));
    } else if(action==='apply') {
      c.folder_id=config.after_binding.folder_id;props.setProperty('RECEIPT_REVIEW_CONFIG_JSON',JSON.stringify(c));
    } else {
      c.enabled=true;props.setProperty('RECEIPT_REVIEW_CONFIG_JSON',JSON.stringify(c));props.setProperty(REVIEW_REGISTER_ALLOWED,'true');
      if(props.getProperty(REVIEW_STOP)!==fence)throw Error('normal_scope_fence_changed');props.deleteProperty(REVIEW_STOP);
    }
    const status=receiptNormalScopeStatus_(),expected=action==='resume';
    if(!same(receiptReviewConfig_(),c) || status.backend_enabled!==expected || status.registration_enabled!==expected ||
       status.stopped===expected || status.script_peers_digest!==record.before_script_peers_digest)throw Error('normal_scope_readback_unknown');
    return {record_digest:command.record_digest,action,financial_write_count:0};
  });
}
function receiptReviewSourceAtRegistration_(source,c,entry,observeOnly=false) {
  if(entry && receiptReviewSharedSource_(entry,c,observeOnly))return;
  const folder=receiptReviewHistoricalFolder_(entry,c);
  const id=source.source_id,root='https://www.googleapis.com/drive/v3/files/'+id;
  const headers={Authorization:'Bearer '+ScriptApp.getOAuthToken()};
  const get=(url)=>{
    let reply;
    try {reply=UrlFetchApp.fetch(url,{method:'get',followRedirects:false,muteHttpExceptions:true,headers});}
    catch(_) {throw Error('review_source_unknown');}
    if(reply.getResponseCode()!==200)throw Error('review_source_unknown');
    return reply;
  };
  const installed=receiptReviewSharedPlan_(c),identity=installed && receiptIdentityRecord_(installed.root,source);
  if(identity) {
    const m=identity.legacy_metadata;
    if(receiptCanonical_(m.parents)!==receiptCanonical_([folder]) || !receiptReviewIdentityOwner_(installed,c,m,folder))
      throw Error('review_source_identity_changed');
    receiptIdentityVerify_(identity,()=>JSON.parse(get(root+'?fields='+encodeURIComponent(REVIEW_IDENTITY_FIELDS)).getContentText()));
    if(receiptCanonical_(receiptIdentityRecord_(receiptReviewSharedPlan_(c).root,source))!==receiptCanonical_(identity))throw Error('review_source_identity_changed');
    return;
  }
  const metadata=()=>{
    let m;
    try {m=JSON.parse(get(root+'?fields=id,version,mimeType,trashed,parents,owners(emailAddress)').getContentText());}
    catch(_) {throw Error('review_source_unknown');}
    if(m.id!==id || m.trashed!==false || m.mimeType!==source.mime_type || m.version!==source.version ||
       receiptCanonical_(m.parents)!==receiptCanonical_([folder]) ||
       receiptCanonical_((m.owners || []).map(x=>x.emailAddress))!==receiptCanonical_([c.owner_email]) ||
       !/^[1-9][0-9]*$/.test(m.version || ''))throw Error('review_source_mismatch');
    return m;
  };
  const before=metadata();
  let bytes;
  try {bytes=get(root+'?alt=media').getContent();}
  catch(_) {throw Error('review_source_unknown');}
  const hash=Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,bytes)
    .map(b=>('0'+((b+256)%256).toString(16)).slice(-2)).join('');
  if(hash!==source.sha256)throw Error('review_source_mismatch');
  if(receiptCanonical_(metadata())!==receiptCanonical_(before))throw Error('review_source_changed');
}
function receiptReviewIdentityOwner_(installed,c,m,folder) {
  if(m.owners[0].emailAddress===c.owner_email)return true;
  const key='receipt_normal_source_owners_v1',policy=installed.root[key],
    owners=[...new Set([c.owner_email,...[...installed.plan.bindings,...(installed.plan.owned_bindings || [])].map(b=>b.metadata.owners[0].emailAddress)])].sort(),
    value={schema:key,folder_id:folder,shared_plan_digest:installed.plan.digest,owners};
  value.digest=receiptSheetsHash_(receiptCanonical_(value));
  if(folder!==c.folder_id || receiptCanonical_(policy)!==receiptCanonical_(value) || !owners.includes(m.owners[0].emailAddress))return false;
  return [c.owner_email,installed.plan.service_account_email].every(mail=>m.permissions.some(p=>p.emailAddress===mail && p.role==='writer'));
}
function receiptReviewEditor_(event,c) {
  // EffectiveUser is the installable trigger owner, never proof of who edited.
  const email=event.user?.getEmail();
  if(!email || email!==c.owner_email)throw Error('review_editor_unverified');
  const ss=SpreadsheetApp.openById(c.spreadsheet_id);
  const owner=ss.getOwner()?.getEmail();
  const editors=ss.getEditors().map(user=>user.getEmail());
  if(email!==owner && !editors.includes(email))throw Error('review_editor_not_authorized');
}
function receiptReviewChange_(ports,changes,verify) {
  if(ports.beforeChange)ports.beforeChange();
  const props=PropertiesService.getScriptProperties();
  props.setProperty(REVIEW_STOP,'outcome_unconfirmed');
  // If *any* response is lost the durable stop stays set, including process death.
  ports.write(changes);
  verify();
  if(ports.afterChange)ports.afterChange();
  props.deleteProperty(REVIEW_STOP);
}

function receiptReviewReadback_(actual,expected,code,table) {
  if(receiptCanonical_(actual.map(row=>row??null))===receiptCanonical_(expected))return;
  const columns=new Set();
  for(let r=0;r<Math.max(actual.length,expected.length);r++) {
    const a=actual[r] || [],e=expected[r] || [];
    for(let col=0;col<Math.max(a.length,e.length);col++)
      if(receiptCanonical_(a[col]??null)!==receiptCanonical_(e[col]??null))columns.add(col+1);
  }
  // Only static table/error names and column numbers; never IDs, cell values,
  // hashes, snapshots, exception messages, or credentials.
  try { console.warn(JSON.stringify({event:'review_readback_mismatch',code,table,columns:[...columns].sort((a,b)=>a-b)})); }
  catch(_) {} // Failed diagnostics must not clear STOP or replace the error.
  throw Error(code);
}

function receiptReviewRegister_(rid,ports,stage=()=>{}) {
  stage('capture');
  const {entries}=receiptReviewCatalog_(ports),table=receiptReviewRequests_(ports,entries);
  const e=entries.find(x=>x.request_id===rid);
  if(!e || entries.slice().reverse().find(x=>x.case_id===e.case_id)!==e || table.slice(1).some(r=>r[0]===rid ||
      (purposeCaseConflict_(entries.find(x=>x.request_id===r[0]),e) && !receiptHostedRetryable_(r))))
    throw Error('review_replay_or_duplicate');
  const capture=()=>{
    const rows=ports.readUI(),found=rows.filter(r=>r[8]==='register:'+rid);
    if(found.length!==1 || rows.filter(r=>r[0]===e.case_id).length!==1 || found[0][0]!==e.case_id)throw Error('review_ui_duplicate_or_mismatch');
    return receiptReviewSnapshot_(found[0],e);
  };
  const snap=capture(),text=receiptCanonical_(snap),hash=receiptSheetsHash_(text);
  if(text.length>(receiptColumnLayout_().max_cell_text || 40000) || table.length>=1000)throw Error('review_capacity');
  if(text!==receiptCanonical_(capture()) || receiptCanonical_(table)!==receiptCanonical_(ports.readRequests()))throw Error('review_capture_changed');
  // Registration permission is independent of backend enabled and GitHub.
  const c=receiptReviewConfig_();receiptReviewRegisterAllowed_();
  stage('source');
    try {if(e.source)receiptReviewSourceAtRegistration_(e.source,c,e);}
  catch(error) {
    if(['review_source_unknown','review_source_changed','review_shared_source_unknown'].includes(error.message))
      PropertiesService.getScriptProperties().setProperty(REVIEW_STOP,'source_unconfirmed');
    throw error;
  }
  const row=[rid,...purposeSourceFields_(e),text,hash,'受付済み','',new Date().toISOString()];
  stage('append');
  receiptReviewChange_(ports,[{tab:RECEIPT_SHEETS_TAB,row:table.length+1,values:row}],()=>{
    const actual=receiptReviewRequests_(ports,entries);
    receiptReviewReadback_(actual,[...table,row],'review_readback_unknown',RECEIPT_SHEETS_TAB);
  });
  stage('decoration');if(ports.updateWarning)ports.updateWarning();
  return {request_id:rid,state:'受付済み'};
}

function receiptReviewEdited(e) {
  if(!e || !e.range || e.range.getSheet().getName()!=='確認' || e.range.getNumRows()!==1 || e.range.getNumColumns()!==1)return null;
  if(receiptColumnActive_()?e.range.getRow()!==receiptColumnLayout_().register_row || e.range.getColumn()<2:
      e.range.getRow()<2 || e.range.getColumn()!==9)return null;
  const match=/^register:([a-f0-9-]{36})$/.exec(e.value);
  if(!match || e.oldValue!=='ready:'+match[1])return null;
  let stage='lock';
  try {return receiptSheetsLocked_(()=>{
    stage='configuration';
    const c=receiptReviewConfig_();receiptReviewRegisterAllowed_();
    const current=receiptReviewSharedPlan_(c);
    if(current && Object.values(current.root.receipt_source_restoration_history || {}).some(v=>v.phase!=='complete'))
      throw Error('review_registration_maintenance');
    const triggers=ScriptApp.getProjectTriggers();
    if(e.range.getSheet().getParent().getId()!==c.spreadsheet_id || e.source?.getId()!==c.spreadsheet_id ||
       triggers.length!==1 || triggers[0].getHandlerFunction()!=='receiptReviewEdited' ||
       triggers[0].getTriggerSourceId()!==c.spreadsheet_id ||
       triggers[0].getEventType()!==ScriptApp.EventType.ON_EDIT ||
       String(triggers[0].getUniqueId())!==String(e.triggerUid))throw Error('review_book_mismatch');
    stage='editor';receiptReviewEditor_(e,c);
    if(receiptColumnActive_()) {
      const ss=SpreadsheetApp.openById(c.spreadsheet_id);
      stage='controls';receiptColumnVerifyControls_(ss,receiptReviewPorts_(c));
    }
    const result=receiptReviewRegister_(match[1],receiptReviewPorts_(c),value=>{stage=value;});
    receiptReviewFailure_(match[1],null,null);return result;
  });}catch(error){receiptReviewFailure_(match[1],stage,error);throw error;}
}
function receiptReviewFailure_(rid,stage,error) {
  // Diagnostics are not acceptance, retry permission, or a STOP reset.
  try {
    const props=PropertiesService.getScriptProperties(),key='RECEIPT_REVIEW_REGISTRATION_FAILURE:'+rid;
    if(!error){props.deleteProperty(key);return;}
    const code=REVIEW_FAILURE_CODES.includes(error.message)?error.message:'registration_failed';
    const phase=REVIEW_FAILURE_STAGES.includes(stage)?stage:'unknown';
    props.setProperty(key,JSON.stringify({stage:phase,code,at:new Date().toISOString()}));
    console.warn(JSON.stringify({event:'registration_failed',stage:phase,code}));
  }catch(_){} // Preserve the original error and every durable fence.
}

/** Execution API entry, NOT doGet/doPost. Owner OAuth only; no HTTP endpoint. */
function receiptReviewBackend(command) {
  return receiptSheetsLocked_(()=>{
    const c=receiptReviewConfig_(),ports=receiptReviewPorts_(c);
    return receiptReviewCommand_(command,ports,c);
  });
}
function receiptReviewCommand_(command,ports,c,authority=null) {
  if(authority)authority.check('command');
  const {rows,entries}=receiptReviewCatalog_(ports),table=receiptReviewRequests_(ports,entries);
  if(['tax_begin','tax_finish'].includes(command.action))return receiptReviewTaxCommand_(command,ports,c,entries,table);
  if(command.action==='policy_recheck')return receiptReviewPolicyCommand_(command,ports,c,entries,table);
  if(command.action==='status') {
    const shared=receiptReviewSharedPlan_(c);
    return {enabled:c.enabled,source_identity:'receipt-source-identity-v1',source_owner_policy:'existing-native-owners-v1',
    registration_root_digest:shared?receiptSheetsHash_(receiptCanonical_(shared.root)):null,
    native_intake_ack:'entry-digest-v1',native_storage_reader:'receipt-hosted-store-v2',ui_width:ports.uiWidth?ports.uiWidth():98,...(ports.uiLayout?ports.uiLayout():{}),
    source_binding_operator:receiptReviewSourceOperatorStatus_(),
    ...(shared?{shared_source_bindings:'native-five-v1',shared_source_binding_digest:shared.plan.digest,shared_source_native_file_id:shared.config.native_file_id}:{}),
    stopped:!!PropertiesService.getScriptProperties().getProperty(REVIEW_STOP),
    case_count:entries.length,request_count:table.length-1,
    processing_count:table.slice(1).filter(r=>['検証中','記帳照合中'].includes(r[7])).length,financial_write_count:0};
  }
  if(command.action==='lookup')return entries.slice().reverse().find(e=>e.schema!==PURPOSE_SCHEMA &&
    (e.source.source_id===command.source_id || e.source.sha256===command.sha256)) || null;
  if(command.action==='lookup_case')return entries.find(e=>e.case_id===command.case_id && e.request_id===command.request_id) || null;
  if(command.action==='pending')return table.slice(1).filter(r=>r[7]==='受付済み').map(r=>r[0]);
  if(command.action==='read') {
    const matches=table.slice(1).filter(r=>r[0]===command.request_id);
    if(matches.length!==1)throw Error('review_request_missing');
    return {row:matches[0],entry:entries.find(e=>e.request_id===command.request_id)};
  }
  receiptReviewEnabled_(c);
  if(command.action==='intake') {
    const e=receiptReviewCase_(command.entry);let row=command.row;
    if(e.source && e.schema===PURPOSE_SCHEMA && (e.kind.startsWith('pdf_') || ['medical','intake'].includes(e.kind)) && receiptReviewSharedPlan_(c))
      receiptReviewSourceAtRegistration_(e.source,c,e);
    const width=ports.uiWidth?ports.uiWidth():98;
    if(width===112 && e.schema!==PURPOSE_SCHEMA)row=purposeExtendGeneral_(row);
    if(width===receiptColumnLayout_().width)row=receiptColumnExpand_(row,e);
    if(entries.some(x=>x.request_id===e.request_id || purposeCaseConflict_(x,e)))
      throw Error('review_intake_duplicate');
    if(row.length!==width || receiptCanonical_(row.slice(81,96))!==receiptCanonical_(receiptReviewMachine_(e)) ||
       row[0]!==e.case_id || (e.schema===PURPOSE_SCHEMA?receiptCanonical_(row)!==receiptCanonical_(width===receiptColumnLayout_().width?receiptColumnExpand_(purposeReviewRow_(e),e):purposeReviewRow_(e)):
         row[1]!=='一般' || row[3]!==e.import_row[6] || row[8]!=='ready:'+e.request_id) ||
       ports.readUI().some(r=>r[0]===e.case_id) || rows.length>=1000)throw Error('review_intake_binding_invalid');
    const text=receiptCanonical_(e);
    if(text.length>(receiptColumnLayout_().max_cell_text || 40000))throw Error('review_case_capacity');
    const stored=[...purposeSourceFields_(e),text,receiptSheetsHash_(text),e.request_id];
    const uiBefore=ports.readUI();
    receiptReviewChange_(ports,[{tab:REVIEW_CASE_TAB,row:rows.length+1,values:stored},
      {tab:'確認',row:uiBefore.length+2,values:row}],()=>{
      receiptReviewReadback_(ports.readCases(),[...rows,stored],'review_intake_readback_unknown',REVIEW_CASE_TAB);
      receiptReviewReadback_(ports.readUI(),[...uiBefore,row],'review_intake_readback_unknown','確認');
    });
    // Decoration failures stop intake; no automatic rerender or overwrite of drafts.
    const props=PropertiesService.getScriptProperties();
    if(ports.beforeDecoration)ports.beforeDecoration();
    props.setProperty(REVIEW_STOP,'decoration_unconfirmed');
    ports.decorate(uiBefore.length+2,e);
    if(ports.afterDecoration)ports.afterDecoration();
    props.deleteProperty(REVIEW_STOP);
    // This acknowledgement follows both independent REST readbacks and the
    // decoration verification. Bind it to this exact request, never a column.
    return e.schema===PURPOSE_SCHEMA?{case_id:e.case_id,request_id:e.request_id,
      entry_digest:receiptSheetsHash_(text),verified:true}:{case_id:e.case_id};
  }
  const index=table.findIndex(r=>r[0]===command.request_id),before=table[index];
  if(index<1 || receiptCanonical_(before)!==receiptCanonical_(command.before))throw Error('review_stale_request');
  let tail;
  if(command.action==='claim' && before[7]==='受付済み') {
    if(authority)authority.acceptance();
    else receiptSheetsAcceptance_(c,PropertiesService.getScriptProperties());
    tail=['検証中','',new Date().toISOString()];
  } else if((command.action==='writing' && before[7]==='検証中') ||
            (command.action==='finish' && ['検証中','記帳照合中'].includes(before[7]))) {
    const result=command.result;
    const allowed=command.action==='writing'?['記帳照合中']:before[7]==='記帳照合中'?['記帳済み','結果不明・照合待ち']:['検証済み・未記帳','修正が必要','保留','結果不明・照合待ち'];
    if(!allowed.includes(result.state) || result.request_id!==before[0] ||
       result.snapshot_digest!==before[6] || result.posting_authority!==false || !receiptHostedResult_(result) ||
       !Array.isArray(result.issues) || result.issues.some(x=>typeof x!=='string' || !/^[a-z0-9_:.-]+$/.test(x)))
      throw Error('review_result_invalid');
    const entry=entries.find(e=>e.request_id===command.request_id);
    if(entry.schema===PURPOSE_SCHEMA)purposeResultBinding_(result,entry);
    if(before[7]==='記帳照合中' && result.plan_digest!==JSON.parse(before[8]).plan_digest)
      throw Error('review_result_plan_changed');
    // Match the existing authority's ensure_ascii=False result format. G's
    // state binding compares Japanese text; snapshots remain ASCII canonical.
    const text=JSON.stringify(Object.fromEntries(Object.keys(result).sort().map(k=>[k,result[k]])));
    tail=[result.state,text,new Date().toISOString()];
  } else throw Error('review_replay_rejected');
  const after=[...before.slice(0,7),...tail];
  receiptSheetsCheckRow_(after,receiptSheetsHash_,true);
  receiptReviewChange_(ports,[{tab:RECEIPT_SHEETS_TAB,row:index+1,column:7,values:tail}],()=>{
    receiptReviewReadback_([ports.readRequests()[index]],[after],'review_transition_unknown',RECEIPT_SHEETS_TAB);
  });
  return after;
}
