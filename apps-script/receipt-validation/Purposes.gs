/** Approved same-tab fields and explicit locked upgrade; no AI/financial clients. */
const PURPOSE_SCHEMA='receipt-review-purpose-v1',PURPOSE_WIDTH=112;
const PURPOSE_FIELDS=['purpose','date','merchant','amount','category','payment','existing_id','before',
  'item','action','pages','partition','kind','reason'];
const PURPOSE_HEADERS=['処理目的','日付','店舗・施設','実支払額・変更後金額','カテゴリ','支払方法',
  '既存取引ID','変更前・比較対象','商品名・補足の修正','対応の選択','PDF対象ページ',
  'PDF区切り・結合','種類・privacy判断','保留・対象外理由'];
const PURPOSE_KINDS={medical:['医療','ACCOUNTING_POST','receipt_confirmation',['date','merchant','amount','category','payment']],
  intake:['種類確認','METADATA_REVIEW','receipt_confirmation',['action','kind']],
  legacy_manual:['原本手入力','ACCOUNTING_POST','receipt_confirmation',['date','merchant','amount','payment','kind']],
  pdf_structure:['PDF構造','STRUCTURE_REVIEW','pdf_registry',['partition']],
  pdf_metadata:['PDF種類','METADATA_REVIEW','pdf_registry',['action','kind']],
  pdf_accounting:['PDF明細','ACCOUNTING_POST','pdf_registry',['date','merchant','amount','payment','action']],
  money:['金銭照合','RECONCILIATION_REVIEW','money',['action']],
  correction:['既存取引修正','TRANSACTION_CORRECTION','corrections',['date','merchant','amount','category','item']],
  hold:['保留','DISPLAY_ONLY','legacy_hold',[]]};
function purposeHoldLabel_(reason,entry=null) {
  if(reason==='native_pdf_unit_item_capacity') {
    let capacity=receiptColumnLayout_().max_items;
    if(entry!==null) {
      const snapshot=JSON.parse(entry.native_snapshot_json);capacity=snapshot.items_capacity??40;
      if(entry.kind!=='pdf_accounting' || !Number.isInteger(capacity) || ![40,100].includes(capacity) ||
         snapshot.items_hold!==reason || snapshot.items_view!==null)throw Error('review_purpose_native_snapshot_changed');
    }
    return 'PDFの商品数が上限'+capacity+'件を超過。欠落・集約・部分記帳せず保留（登録不可）';
  }
  if(reason==='native_pdf_sensitive_manual_connection_required')return '医療・給与を含むPDFの既存手入力接続を確認待ち（登録不可）';
  if(reason==='native_pdf_native_complete')return '旧履歴では処理完了。再登録せず保持（登録不可）';
  if(reason==='native_pdf_existing_confirmation_hold')return '保存済み入力・確認準備との照合待ち。旧履歴を保持（登録不可）';
  if(reason.startsWith('LEGACY_UNMAPPED_HOLD'))return 'LEGACY_UNMAPPED_HOLD：原本版・候補の対応確認待ち（登録不可）';
  return {native_pending_unknown_no_retry:'旧処理の結果不明・再送禁止（登録不可）',
    native_source_revision_hold:'原本版が変わったため保留（登録不可）',
    native_pdf_connection_and_source_version_required:'PDFの原本版・既存認証接続を確認待ち（登録不可）',
    native_pdf_complete_page_inventory_required:'PDFの全ページ対応を確認待ち（登録不可）',
    native_pdf_registration_owner_binding_required:'PDFの原本所有者と既存受付の対応を確認待ち（登録不可）',
    native_pdf_unit_item_connection_required:'PDFの商品別入力・既存記帳接続を確認待ち（登録不可）'}[reason] || reason;
}
function purposeLiteral_(v) {
  return typeof v==='string' && v.length<=4000 && !v.startsWith('=') ||
    typeof v==='number' && Number.isFinite(v) && Math.abs(v)<=99999999;
}
function purposeKeys_(value,keys) {
  return value && typeof value==='object' && !Array.isArray(value) &&
    Object.keys(value).sort().join(',')===[...keys].sort().join(',');
}
function purposeReviewCase_(e) {
  const keys=['schema','case_id','kind','purpose','native_ref','native_snapshot_json','source','original_url',
    'display','draft','categories','choices','hold_reason','request_id','baseline_digest'];
  if(!purposeKeys_(e,keys) || e.schema!==PURPOSE_SCHEMA || !Object.prototype.hasOwnProperty.call(PURPOSE_KINDS,e.kind))
    throw Error('review_purpose_case_invalid');
  const [label,purpose,owner,editable]=PURPOSE_KINDS[e.kind],ref=e.native_ref;
  if(e.purpose!==purpose || !purposeKeys_(ref,['namespace','key','snapshot_digest']) ||
     ref.namespace!==owner || typeof ref.key!=='string' || !ref.key || ref.key.length>500 ||
     typeof e.native_snapshot_json!=='string' || !JSON.parse(e.native_snapshot_json) ||
     typeof JSON.parse(e.native_snapshot_json)!=='object' || Array.isArray(JSON.parse(e.native_snapshot_json)) ||
     ref.snapshot_digest!==receiptSheetsHash_(e.native_snapshot_json) ||
     e.case_id!=='native:'+receiptSheetsHash_(receiptCanonical_([owner,ref.key,purpose])).slice(0,40) ||
     !purposeKeys_(e.display,['existing_id','before','pages']) || !Object.values(e.display).every(purposeLiteral_) ||
     !purposeKeys_(e.draft,[...editable,'note']) || !Object.values(e.draft).every(purposeLiteral_) ||
     ['categories','choices'].some(k=>!Array.isArray(e[k]) || new Set(e[k]).size!==e[k].length ||
       e[k].some(v=>typeof v!=='string' || !v || v.length>500)) ||
     typeof e.original_url!=='string' || typeof e.hold_reason!=='string' || e.hold_reason.length>2000 || e.kind==='hold' && !e.hold_reason ||
     !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(e.request_id))
    throw Error('review_purpose_case_invalid');
  const s=e.source;
  if(s!==null) {
    if(!purposeKeys_(s,['source_id','version','sha256','mime_type','classification']) ||
       Object.values(s).some(v=>typeof v!=='string') ||
       !/^[A-Za-z0-9_-]{10,150}$/.test(s.source_id) || !/^[1-9][0-9]*$/.test(s.version) ||
       !/^[a-f0-9]{64}$/.test(s.sha256) || !['image/png','image/jpeg','image/heic','image/heif','application/pdf'].includes(s.mime_type) ||
       !['normal','medical','unknown'].includes(s.classification) || e.kind==='medical' && s.classification!=='medical' ||
       e.original_url!=='https://drive.google.com/file/d/'+s.source_id+'/view')throw Error('review_purpose_case_invalid');
  } else {
    const notice=e.kind==='money' && /^https:\/\/mail\.google\.com\/mail\/u\/0\/#all\/[A-Za-z0-9_-]+$/.test(e.original_url) &&
      JSON.parse(e.native_snapshot_json).record?.original_url===e.original_url;
    const held=e.hold_reason && /^https:\/\/drive\.google\.com\/file\/d\/[A-Za-z0-9_-]{10,150}\/view$/.test(e.original_url);
    if(e.original_url && !notice && !held ||
       ['intake','medical','pdf_structure','pdf_metadata','pdf_accounting'].includes(e.kind) && !e.hold_reason)
      throw Error('review_purpose_case_invalid');
  }
  const base={...e};delete base.request_id;delete base.baseline_digest;
  if(e.baseline_digest!==receiptSheetsHash_(receiptCanonical_(base)) || receiptCanonical_(e).length>(receiptColumnLayout_().max_cell_text || 40000))
    throw Error('review_purpose_case_invalid');
  return e;
}
function purposeReviewMachine_(e) {
  const s=e.source || {source_id:'',version:'',sha256:''};
  return [e.case_id,s.source_id,s.version,s.sha256,...Array(8).fill(''),e.request_id,'purpose-v1',e.baseline_digest];
}
function purposeReviewRow_(e) {
  purposeReviewCase_(e);
  const row=Array(112).fill('');
  row.splice(0,3,e.case_id,PURPOSE_KINDS[e.kind][0],e.original_url);
  row.splice(6,3,purposeHoldLabel_(e.hold_reason,e) || '編集中・未登録',e.draft.note,e.hold_reason?'':'ready:'+e.request_id);
  row.splice(81,15,...purposeReviewMachine_(e));
  const values={...e.draft,...e.display,purpose:e.purpose,reason:purposeHoldLabel_(e.hold_reason,e)};
  row.splice(98,14,...PURPOSE_FIELDS.map(f=>values[f]??''));
  if(e.kind==='legacy_manual') {
    for(let i=0;i<8;i++)row.splice(9+9*i,9,'','','','','','商品','指定なし','採用',false);
    row.splice(3,3,e.draft.amount,0,e.draft.amount);row[96]='不明';
  }
  if(e.kind==='pdf_accounting') {
    const view=JSON.parse(e.native_snapshot_json).items_view;
    if(view) {
      for(let i=0;i<receiptColumnLayout_().legacy_items;i++)row.splice(9+9*i,9,...view.cells.slice(i*9,(i+1)*9));
      row.splice(3,3,e.draft.amount,view.item_ids.reduce((s,_,i)=>s+view.cells[i*9+2],0),0);
    }
  }
  return row;
}
function purposeReviewSnapshot_(row,e) {
  purposeReviewCase_(e);
  if(e.hold_reason)throw Error('review_purpose_display_only_hold');
  const expanded=row.length===receiptColumnLayout_().width;
  const expected=expanded?receiptColumnExpand_(purposeReviewRow_(e),e):purposeReviewRow_(e),editable=PURPOSE_KINDS[e.kind][3],columns=[7,...editable.map(f=>98+PURPOSE_FIELDS.indexOf(f))];
  const manual=['legacy_manual','pdf_accounting'].includes(e.kind);
  if(manual)columns.push(...Array.from({length:72},(_,i)=>9+i));
  if(e.kind==='legacy_manual')columns.push(96);
  if(manual && expanded)columns.push(...Array.from({length:receiptColumnLayout_().width-112},(_,i)=>112+i));
  if(row.length!==expected.length || row[8]!=='register:'+e.request_id ||
     row.some((v,n)=>!columns.includes(n) && !(manual?[4,5,6,8]:[6,8]).includes(n) && receiptCanonical_(v)!==receiptCanonical_(expected[n])) ||
     columns.some(n=>!purposeLiteral_(row[n]) && !(manual && (n>=17 && n<=80 && n%9===8 || n>=112 && (n-112)%9===8) && typeof row[n]==='boolean')))throw Error('review_purpose_row_binding_invalid');
  const inputs=Object.fromEntries(editable.map(f=>[f,row[98+PURPOSE_FIELDS.indexOf(f)]]));inputs.note=row[7];
  if(manual)inputs.items=receiptColumnItems_(row);
  if(e.kind==='legacy_manual')inputs.tax_mode=row[96];
  return {schema:e.schema,case_id:e.case_id,source:e.source,purpose:e.purpose,native_ref:e.native_ref,
    baseline_digest:e.baseline_digest,input_version:receiptSheetsHash_(receiptCanonical_(inputs)),inputs};
}
function purposeExtendGeneral_(row) {
  if(row.length===98)return [...row,'ACCOUNTING_POST',...Array(13).fill('')];
  if(row.length!==112 || receiptCanonical_(row.slice(98))!==receiptCanonical_(['ACCOUNTING_POST',...Array(13).fill('')]))
    throw Error('review_purpose_general_fields_changed');
  return row.slice();
}
function purposeSourceFields_(e) {
  const s=e.source || {source_id:'',version:'',sha256:''};return [e.case_id,s.source_id,s.version,s.sha256];
}
function purposeCaseConflict_(a,b) {
  if(a.case_id===b.case_id)return true;
  if(a.schema===PURPOSE_SCHEMA && b.schema===PURPOSE_SCHEMA)return false; // Native owners arbitrate Unit/purpose overlap.
  const overlap=a.source && b.source && (a.source.source_id===b.source.source_id || a.source.sha256===b.source.sha256);
  if(!overlap)return false;
  // A whole-source ordinary financial owner cannot be reminted as a native
  // financial case. Metadata is not a new whole-source accounting owner.
  const native=a.schema===PURPOSE_SCHEMA?a:b.schema===PURPOSE_SCHEMA?b:null;
  return !native || native.purpose==='ACCOUNTING_POST';
}
function purposeSnapshotBinding_(s,e) {
  if(s?.schema==='receipt-review-automatic-v1')return receiptAutomaticSnapshotBinding_(s,e);
  const manual=['legacy_manual','pdf_accounting'].includes(e.kind);
  if(!purposeKeys_(s,['schema','case_id','source','purpose','native_ref','baseline_digest','input_version','inputs']) ||
     ['schema','case_id','source','purpose','native_ref','baseline_digest'].some(k=>receiptCanonical_(s[k])!==receiptCanonical_(e[k])) ||
     !purposeKeys_(s.inputs,[...PURPOSE_KINDS[e.kind][3],'note',...(manual?['items']:[]),...(e.kind==='legacy_manual'?['tax_mode']:[])]) ||
     !Object.entries(s.inputs).filter(([k])=>!(manual && k==='items')).every(([,v])=>purposeLiteral_(v)) ||
     manual && (!Array.isArray(s.inputs.items) || ![72,360,900].includes(s.inputs.items.length) ||
       s.inputs.items.some((v,n)=>!purposeLiteral_(v) && !(n%9===8 && typeof v==='boolean'))) ||
     s.input_version!==receiptSheetsHash_(receiptCanonical_(s.inputs)) || e.hold_reason)
    throw Error('review_purpose_snapshot_invalid');
}
function receiptCandidateLayout_() {
  return typeof receiptColumnLayout_==='function'?receiptColumnLayout_():REVIEW_COLUMN_LAYOUT;
}
function receiptAutomaticSnapshotBinding_(s,e) {
  const m=receiptCandidateLayout_(),width=s?.inputs?.cells?.length+3,
    allowed=[m.width,...(typeof REVIEW_COLUMN_LAYOUT_V1==='object'?[REVIEW_COLUMN_LAYOUT_V1.width]:[])],
    expected=receiptColumnExpand_(purposeReviewRow_(e),e).slice(0,width),cells=expected.filter((_,i)=>![4,5,6].includes(i));
  if(e.kind!=='pdf_accounting' || e.purpose!=='ACCOUNTING_POST' || e.hold_reason ||
     !purposeKeys_(s,['schema','case_id','source','baseline_digest','input_version','inputs']) ||
     ['case_id','source','baseline_digest'].some(k=>receiptCanonical_(s[k])!==receiptCanonical_(e[k])) ||
     !allowed.includes(width) || !purposeKeys_(s.inputs,['cells']) || receiptCanonical_(s.inputs.cells)!==receiptCanonical_(cells) ||
     s.input_version!==receiptSheetsHash_(receiptCanonical_(s.inputs)))throw Error('normal_candidate_snapshot_invalid');
}
function purposeResultBinding_(r,e) {
  if(r.purpose!==e.purpose || !['ACCOUNTING_POST','TRANSACTION_CORRECTION'].includes(e.purpose) &&
     r.financial_write_count!==0 && r.state!=='結果不明・照合待ち')throw Error('review_purpose_result_invalid');
}
function purposeReviewResultFormula_(e,at=n=>'INDEX('+receiptReviewColumn_(n)+':'+receiptReviewColumn_(n)+',ROW())') {
  const quoted=s=>'"'+String(s).replace(/"/g,'""')+'"';
  if(e.hold_reason)return '='+quoted(purposeHoldLabel_(e.hold_reason,e));
  const tab="'_receipt_requests'!",catalog="'_receipt_cases'!";
  const value=(key,expression)=>'REGEXMATCH(res,"""'+key+'"":"""&'+expression+'&"""" )';
  const zero='REGEXMATCH(res,"""financial_write_count"":0[,}]")';
  const reasons='SUBSTITUTE(SUBSTITUTE(SUBSTITUTE(REGEXEXTRACT(res,"""issues"":\\[([^]]*)\\]"),"native_snapshot_changed","元の情報を再確認してください"),"native_validation_required","原本・入力・カテゴリを確認してください"),"native_connection_unavailable","既存処理の接続を確認待ち")';
  const posted='AND(st="記帳済み",REGEXMATCH(res,"""financial_write_count"":[1-9][0-9]*[,}]"),'+
    'REGEXMATCH(res,"""exact_readback"":true[,}]"),REGEXMATCH(res,"""plan_digest"":""[a-f0-9]{64}"""))';
  const draft='IF(LEFT(TO_TEXT('+at(9)+'),6)="ready:","編集中・未登録","結果不明・照合待ち")';
  const previous='IFERROR(LET(h,FILTER('+tab+'A2:J1000,'+tab+'B2:B1000='+at(1)+'),n,ROWS(h),'+
    'prid,INDEX(h,n,1),st,INDEX(h,n,8),res,INDEX(h,n,9),dg,INDEX(h,n,7),'+
    'ok,AND('+at(1)+'='+at(82)+','+at(2)+'='+quoted(PURPOSE_KINDS[e.kind][0])+','+at(99)+'='+quoted(e.purpose)+','+at(3)+'='+quoted(e.original_url)+',LEFT(TO_TEXT('+at(9)+'),6)="ready:",'+
    'COUNTIFS('+catalog+'A2:A1000,'+at(1)+','+catalog+'G2:G1000,prid)=1,'+
    'REGEXMATCH(INDEX(h,n,6),"""baseline_digest"":"""&'+at(96)+'&""""),'+
    'OR(st="保留",st="修正が必要"),'+zero+',REGEXMATCH(res,"""posting_authority"":false[,}]"),'+
    value('purpose',at(99))+','+value('request_id','prid')+','+value('snapshot_digest','dg')+','+value('state','st')+'),'+
    'IF(ok,"前回 "&st&"（登録時の内容） "&'+reasons+'&" / 修正後に登録",'+draft+')),'+draft+')';
  return '=IF('+at(1)+'="","",IFERROR(LET(rid,'+at(94)+',rs,FILTER('+tab+'A2:J1000,'+tab+'A2:A1000=rid),'+
    'st,INDEX(rs,1,8),res,INDEX(rs,1,9),dg,INDEX(rs,1,7),'+
    'ok,AND(ROWS(rs)=1,INDEX(rs,1,2)='+at(1)+','+at(1)+'='+at(82)+','+at(2)+'='+quoted(PURPOSE_KINDS[e.kind][0])+','+at(99)+'='+quoted(e.purpose)+','+at(3)+'='+quoted(e.original_url)+','+
    'INDEX(rs,1,3)='+at(83)+',INDEX(rs,1,4)='+at(84)+',INDEX(rs,1,5)='+at(85)+','+
    'COUNTIFS('+catalog+'A2:A1000,'+at(1)+','+catalog+'G2:G1000,rid)=1,'+
    'REGEXMATCH(INDEX(rs,1,6),"""baseline_digest"":"""&'+at(96)+'&"""")),'+
    'IF(NOT(ok),"結果不明・照合待ち",IF(OR(st="受付済み",st="検証中"),st&"・照合待ち",'+
    'IF(AND(REGEXMATCH(res,"""posting_authority"":false[,}]"),'+value('purpose',at(99))+','+
    value('request_id','rid')+','+value('snapshot_digest','dg')+','+value('state','st')+','+
    'OR(AND(OR(st="検証済み・未記帳",st="修正が必要",st="保留"),'+zero+'),'+
    (['ACCOUNTING_POST','TRANSACTION_CORRECTION'].includes(e.purpose)?posted:'FALSE')+')),'+
    'IF(st="記帳済み","記帳済み（読戻し確認済み）",IF(st="検証済み・未記帳",'+
    quoted(e.kind==='correction'?'修正内容を検証済み・未反映':e.kind==='money'?'対応内容を検証済み・未反映':'入力を検証済み・未記帳')+
    ',st&"（登録時の内容） "&'+reasons+')),"結果不明・照合待ち")))),'+
    previous+'))';
}
function purposeReviewDecorate_(ss,number,e) {
  purposeReviewCase_(e);
  const sheet=ss.getSheetByName('確認');
  if(sheet.getMaxColumns()!==112)throw Error('review_purpose_upgrade_required');
  receiptReviewHideConfirmationColumns_(sheet);
  sheet.getRange(number,10,1,89).clearDataValidations();
  if(e.hold_reason)sheet.getRange(number,9).clearDataValidations();
  else sheet.getRange(number,9).setDataValidation(SpreadsheetApp.newDataValidation()
    .requireCheckbox('register:'+e.request_id,'ready:'+e.request_id).setAllowInvalid(false).build());
  sheet.getRange(number,9).setNote(e.hold_reason?'表示専用・登録できません':
    PURPOSE_KINDS[e.kind][0]+'の表示内容を'+e.purpose+'として登録します。登録だけでは金融権限を発行しません。');
  const dropdown=(column,values)=>{
    if(values.length)sheet.getRange(number,column).setDataValidation(SpreadsheetApp.newDataValidation()
      .requireValueInList(values,true).setAllowInvalid(false).build());
  };
  if(PURPOSE_KINDS[e.kind][3].includes('category'))dropdown(103,e.categories);
  if(PURPOSE_KINDS[e.kind][3].includes('action'))dropdown(108,e.choices);
  if(e.kind==='intake')dropdown(111,['一般（非医療）','医療','給与','対象外','判断不可']);
  if(e.kind==='legacy_manual') {
    dropdown(111,['一般（非医療）','医療','判断不可']);
    sheet.getRange(number,4).setNote('旧解析の総額。原本と比較し、右側の実支払額を修正してください。');
    sheet.getRange(number,100,1,3).setNote('旧解析値を初期表示。原本から日付・店舗・実支払額を確認・訂正してください。');
    for(let i=0;i<8;i++) {
      const start=10+i*9,categories=e.categories.map(c=>c.split('｜'));
      dropdown(start+3,[...new Set(categories.map(c=>c[0]))]);dropdown(start+4,[...new Set(categories.map(c=>c[1]))]);
      dropdown(start+5,['商品','外税','値引き']);dropdown(start+6,['指定なし',...Array.from({length:8},(_,j)=>'商品'+(j+1))]);
      dropdown(start+7,['採用','除外']);
    }
    dropdown(97,['税込','税別','不明']);
    const totals=receiptHostedManualTotalFormulas_();
    sheet.getRange(number,5).setFormula(totals[0]);
    sheet.getRange(number,6).setFormula(totals[1]);
  }
  sheet.getRange(number,7).setFormula(purposeReviewResultFormula_(e));
  SpreadsheetApp.flush();
}
function purposeReviewUpgradePlan_(rows,entries) {
  if(rows.some(r=>r.length!==98) || entries.some(e=>e.schema===PURPOSE_SCHEMA))throw Error('review_purpose_upgrade_scope_invalid');
  const seen=new Set(),changes=[];
  rows.forEach((r,i)=>{
    if(!r[0] || seen.has(r[0]))throw Error('review_purpose_upgrade_identity_invalid');seen.add(r[0]);
    const e=entries.slice().reverse().find(e=>e.case_id===r[0]);
    if(!e || receiptCanonical_(r.slice(81,96))!==receiptCanonical_(receiptReviewMachine_(e)))
      throw Error('review_purpose_upgrade_identity_invalid');
    changes.push({tab:'確認',row:i+2,column:98,values:purposeExtendGeneral_(r).slice(98)});
  });
  return {before_width:98,after_width:112,header_append:PURPOSE_HEADERS,changes,
    preserved_prefix_digest:receiptSheetsHash_(receiptCanonical_(rows)),financial_write_count:0,creates_sheets:false};
}
function purposeReviewUpgradeRequests_(plan,sheetId) {
  if(!Number.isSafeInteger(sheetId) || sheetId<0 || plan.before_width!==98 || plan.after_width!==112 ||
     plan.financial_write_count!==0 || plan.creates_sheets!==false ||
     receiptCanonical_(plan.header_append)!==receiptCanonical_(PURPOSE_HEADERS) ||
     plan.changes.some(c=>c.tab!=='確認' || c.row<2 || c.column!==98 ||
       receiptCanonical_(c.values)!==receiptCanonical_(['ACCOUNTING_POST',...Array(13).fill('')])))
    throw Error('review_purpose_upgrade_scope_invalid');
  const put=(row,values)=>({updateCells:{range:{sheetId,startRowIndex:row,endRowIndex:row+1,startColumnIndex:98,endColumnIndex:112},
    rows:[{values:values.map(v=>({userEnteredValue:{stringValue:v}}))}],fields:'userEnteredValue'}});
  return [{appendDimension:{sheetId,dimension:'COLUMNS',length:14}},put(0,PURPOSE_HEADERS),
    ...plan.changes.map(c=>put(c.row-1,c.values)),
    {updateDimensionProperties:{range:{sheetId,dimension:'COLUMNS',startIndex:98,endIndex:112},
      properties:{hiddenByUser:false,pixelSize:160},fields:'hiddenByUser,pixelSize'}}];
}
function purposeReviewVerifyUpgrade_(before,after) {
  if(before.length!==after.length || before.some((row,i)=>row.length!==98 || after[i].length!==112 ||
     receiptCanonical_(row)!==receiptCanonical_(after[i].slice(0,98)) ||
     receiptCanonical_(after[i].slice(98))!==receiptCanonical_(['ACCOUNTING_POST',...Array(13).fill('')])))
    throw Error('review_purpose_upgrade_readback_changed');
  return {preserved_prefix_digest:receiptSheetsHash_(receiptCanonical_(before)),financial_write_count:0};
}

function purposeReviewUpgradeObservation_(c,columns) {
  if(![98,112].includes(columns))throw Error('review_purpose_upgrade_scope_invalid');
  const fields='spreadsheetId,sheets(properties,protectedRanges,data(startRow,startColumn,columnMetadata,rowMetadata,rowData(values(userEnteredValue,effectiveValue,userEnteredFormat,dataValidation,note))))';
  const response=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+
    '?ranges='+encodeURIComponent("'確認'!A1:"+receiptReviewColumn_(columns)+'1000')+'&fields='+encodeURIComponent(fields),
    {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
  if(response.getResponseCode()!==200)throw Error('review_purpose_upgrade_read_unknown');
  const body=JSON.parse(response.getContentText()),s=body.sheets?.[0],g=s?.properties?.gridProperties,d=s?.data?.[0];
  if(body.spreadsheetId!==c.spreadsheet_id || body.sheets?.length!==1 || s.properties.title!=='確認' ||
     !Number.isSafeInteger(s.properties.sheetId) || ![98,112].includes(g?.columnCount) ||
     !Number.isSafeInteger(g.rowCount) || g.rowCount<1 || g.rowCount>1000 || s.data?.length!==1 ||
     (d.startRow || 0)!==0 || (d.startColumn || 0)!==0 || (d.rowData || []).length>g.rowCount)
    throw Error('review_purpose_upgrade_observation_invalid');
  const raw=d.rowData || [];
  if(raw.some(r=>(r.values || []).length>columns))throw Error('review_purpose_upgrade_observation_invalid');
  const values=raw.map(r=>Array.from({length:columns},(_,i)=>{
    const v=r.values?.[i]?.effectiveValue || {},keys=Object.keys(v);
    if(!keys.length)return '';
    if(keys.length!==1 || !['stringValue','numberValue','boolValue'].includes(keys[0]) ||
       typeof v[keys[0]]!==({stringValue:'string',numberValue:'number',boolValue:'boolean'})[keys[0]])
      throw Error('review_purpose_upgrade_cell_invalid');
    return v[keys[0]];
  }));
  while(values.length && values[values.length-1].every(v=>v===''))values.pop();
  const prefix=raw.map(r=>Array.from({length:98},(_,i)=>{
    const cell=r.values?.[i] || {},out={};
    for(const k of ['userEnteredValue','userEnteredFormat','dataValidation','note'])
      if(k in cell)out[k]=cell[k];
    return out;
  }));
  while(prefix.length && prefix[prefix.length-1].every(v=>Object.keys(v).length===0))prefix.pop();
  const properties=JSON.parse(JSON.stringify(s.properties));delete properties.gridProperties.columnCount;
  return {width:g.columnCount,sheet_id:s.properties.sheetId,values,
    prefix:{properties,protectedRanges:s.protectedRanges || [],cells:prefix,
      columnMetadata:(d.columnMetadata || []).slice(0,98),rowMetadata:d.rowMetadata || []}};
}

function receiptReviewUpgradeUnified() {
  receiptColumnRequireLegacy_();
  // Administrative metadata operation only, after separate deployment/book approval.
  // Registration remains OFF. Never invoke a setup that regenerates old drafts.
  return receiptSheetsLocked_(()=>{
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties(),initial=props.getProperties();
    if(c.enabled || ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)) || props.getProperty(REVIEW_STOP)!==null)
      throw Error('review_purpose_upgrade_requires_stopped_intake');
    const ss=SpreadsheetApp.openById(c.spreadsheet_id);
    if(ss.getId()!==c.spreadsheet_id || ss.getOwner()?.getEmail()!==c.owner_email)
      throw Error('review_purpose_upgrade_book_owner_mismatch');
    const ports=receiptReviewPorts_(c),catalog=receiptReviewCatalog_(ports),requests=receiptReviewRequests_(ports,catalog.entries);
    if(requests.slice(1).some(r=>['受付済み','検証中','記帳照合中','結果不明・照合待ち'].includes(r[7])))
      throw Error('review_purpose_upgrade_pending_no_retry');
    const before=purposeReviewUpgradeObservation_(c,98);
    if(before.width!==98)throw Error('review_purpose_upgrade_requires_98_columns');
    const rows=before.values.slice(1),plan=purposeReviewUpgradePlan_(rows,catalog.entries);
    const changes=purposeReviewUpgradeRequests_(plan,before.sheet_id);
    const fence='unified_upgrade_started:'+receiptSheetsHash_(receiptCanonical_(before.prefix));
    props.setProperty(REVIEW_STOP,fence);
    const response=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+':batchUpdate',
      {method:'post',contentType:'application/json',followRedirects:false,muteHttpExceptions:true,
       headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()},payload:JSON.stringify({requests:changes})});
    // A lost response retains STOP even if some/all columns arrived. No resend.
    if(response.getResponseCode()!==200)throw Error('review_purpose_upgrade_write_unknown');
    const after=purposeReviewUpgradeObservation_(c,112);
    if(after.width!==112 || after.sheet_id!==before.sheet_id ||
       receiptCanonical_(after.prefix)!==receiptCanonical_(before.prefix) ||
       receiptCanonical_(after.values[0]?.slice(98))!==receiptCanonical_(PURPOSE_HEADERS))
      throw Error('review_purpose_upgrade_readback_changed');
    purposeReviewVerifyUpgrade_(rows,after.values.slice(1));
    receiptReviewReadback_(ports.readCases(),catalog.rows,'review_purpose_upgrade_catalog_changed',REVIEW_CASE_TAB);
    receiptReviewReadback_(ports.readRequests(),requests,'review_purpose_upgrade_history_changed',RECEIPT_SHEETS_TAB);
    const current=props.getProperties();delete current[REVIEW_STOP];
    if(props.getProperty(REVIEW_STOP)!==fence || receiptCanonical_(current)!==receiptCanonical_(initial))
      throw Error('review_purpose_upgrade_configuration_changed');
    // Clear only THIS completed marker after exact independent readbacks.
    props.deleteProperty(REVIEW_STOP);
    return {ui_width:112,preserved_prefix_digest:plan.preserved_prefix_digest,
      registration_enabled:false,financial_write_count:0,creates_sheets:false};
  });
}
