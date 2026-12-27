/** One case per column. Presentation adapter only; same owner/ScriptLock/store. */
const REVIEW_COLUMN_PROPERTY='RECEIPT_REVIEW_LAYOUT_JSON';
const REVIEW_COLUMN_METADATA='receipt_review_case_column_v1';
function receiptColumnLayout_() {
  const raw=PropertiesService.getScriptProperties().getProperty(REVIEW_COLUMN_PROPERTY);
  if(raw===null)return REVIEW_COLUMN_LAYOUT_V1;
  let value;try {value=JSON.parse(raw);}catch(_){throw Error('review_layout_unbound');}
  if(!purposeKeys_(value,['schema','digest']))throw Error('review_layout_unbound');
  const m=[REVIEW_COLUMN_LAYOUT,REVIEW_COLUMN_LAYOUT_V1].find(x=>x.schema===value.schema && x.digest===value.digest);
  if(!m)throw Error('review_layout_unbound');
  return m;
}
function receiptColumnRowCapacity_(row) {
  return row.length===REVIEW_COLUMN_LAYOUT.width?REVIEW_COLUMN_LAYOUT.max_items:
    row.length===REVIEW_COLUMN_LAYOUT_V1.width?REVIEW_COLUMN_LAYOUT_V1.max_items:REVIEW_COLUMN_LAYOUT.legacy_items;
}
function receiptColumnActive_() {
  const raw=PropertiesService.getScriptProperties().getProperty(REVIEW_COLUMN_PROPERTY);
  if(raw===null)return false;
  let value;try {value=JSON.parse(raw);}catch(_){throw Error('review_layout_unbound');}
  if(!purposeKeys_(value,['schema','digest']) || value.schema!==receiptColumnLayout_().schema || value.digest!==receiptColumnLayout_().digest)
    throw Error('review_layout_unbound');
  return true;
}
function receiptColumnRequireLegacy_() {
  if(receiptColumnActive_())throw Error('review_legacy_ui_retired');
}
function receiptColumnOffset_(i,m=receiptColumnLayout_()) {
  if(!Number.isInteger(i) || i<0 || i>=m.max_items)throw Error('review_item_capacity');
  return i<m.legacy_items?9+i*m.item_width:m.prefix_width+(i-m.legacy_items)*m.item_width;
}
function receiptColumnItems_(row) {
  const count=receiptColumnRowCapacity_(row),m=receiptColumnLayout_();
  return Array.from({length:count},(_,i)=>row.slice(receiptColumnOffset_(i,m),receiptColumnOffset_(i,m)+9)).flat();
}
function receiptColumnKeys_(e,count) {
  const keys=e.schema==='receipt-review-b1'?e.candidate_rows.slice(0,count).map(r=>r[0]):
    e.kind==='pdf_accounting'?(JSON.parse(e.native_snapshot_json).items_view?.item_ids || []).slice(0,count):[];
  for(let i=keys.length;i<count;i++)keys.push('new:'+receiptSheetsHash_(receiptCanonical_([e.case_id,i])).slice(0,24));
  if(e.schema==='receipt-review-b1' && receiptCanonical_(keys.slice(0,REVIEW_COLUMN_LAYOUT.legacy_items))!==receiptCanonical_(e.slots))
    throw Error('review_item_binding');
  return keys;
}
function receiptColumnExpand_(row,e,m=receiptColumnLayout_()) {
  if(row.length===m.width)return row.slice();
  if(row.length===98)row=purposeExtendGeneral_(row);
  if(![m.prefix_width,REVIEW_COLUMN_LAYOUT_V1.width].includes(row.length) || row.length>m.width)throw Error('review_layout_width');
  const previous=receiptColumnRowCapacity_(row),out=[...row,...Array(m.width-row.length).fill('')],ordinary=e.schema==='receipt-review-b1';
  const originals=ordinary?receiptReviewOriginals_(e):[];
  if(ordinary) {
    if(originals.length>m.max_items)out[6]='保留：商品数上限'+m.max_items+'件';
    else if(String(row[6]).startsWith('保留：商品数上限'))out[6]='編集中・未登録';
  }
  for(let i=previous;i<m.max_items;i++) {
    let values=ordinary || e.kind==='legacy_manual'?['','','','','','商品','指定なし','採用',false]:Array(9).fill('');
    if(ordinary && i<originals.length) {
      const p=originals[i];values=[p.name,p.quantity,p.amount,...(p.category || ['','']),
        {product:'商品',tax:'外税',discount:'値引き'}[p.kind],'指定なし','採用',false];
    }
    out.splice(receiptColumnOffset_(i,m),9,...values);
  }
  if(e.kind==='pdf_accounting') {
    const view=JSON.parse(e.native_snapshot_json).items_view;
    if(view)for(let i=previous===m.legacy_items?0:previous;i<m.max_items;i++) {
      const values=view.cells.slice(i*9,(i+1)*9);
      out.splice(receiptColumnOffset_(i,m),9,...(values.length?values:Array(9).fill('')));
    }
  }
  return out;
}
function receiptColumnValue_(row,e,key,m=receiptColumnLayout_()) {
  if(Number.isInteger(key))return row[key];
  const ordinary=e.schema==='receipt-review-b1';
  if(key==='date')return ordinary?e.import_row[4]:row[99];
  if(key==='merchant')return ordinary?e.import_row[5]:row[100];
  if(key==='amount')return ordinary?row[3]:row[101];
  if(key==='purpose')return m.purpose_labels[row[98]];
  if(key==='item_count')return Math.max(ordinary?e.candidate_rows.length:0,Array.from({length:m.max_items},(_,i)=>!!row[receiptColumnOffset_(i,m)]).filter(Boolean).length);
  if(key==='legend')return m.legend;
  if(key==='section')return '商品01〜'+m.max_items+'（上限超過は登録不可）';
  if(key==='layout')return m.schema;
  if(key.startsWith('heading:'))return '商品'+String(Number(key.split(':')[1])+1).padStart(2,'0');
  throw Error('review_layout_field');
}
function receiptColumnTo_(row,e,m=receiptColumnLayout_()) {
  row=receiptColumnExpand_(row,e,m);
  return m.fields.map(([,key])=>receiptColumnValue_(row,e,key,m));
}
function receiptColumnFrom_(values,e,m=receiptColumnLayout_()) {
  if(values.length!==m.fields.length)throw Error('review_layout_height');
  const row=Array(m.width).fill('');
  m.fields.forEach(([,key],i)=>{if(Number.isInteger(key))row[key]=values[i];});
  row[98]=e.schema==='receipt-review-b1'?'ACCOUNTING_POST':e.purpose;
  if(e.schema!=='receipt-review-b1')for(const [key,index] of [['date',99],['merchant',100],['amount',101]])
    row[index]=values[m.fields.findIndex(f=>f[1]===key)];
  if(values.some((v,i)=>!Number.isInteger(m.fields[i][1]) && receiptCanonical_(v)!==receiptCanonical_(receiptColumnValue_(row,e,m.fields[i][1],m))) ||
     row[0]!==e.case_id || row[93]!==e.request_id || receiptCanonical_(row.slice(81,96))!==receiptCanonical_(receiptReviewMachine_(e)))
    throw Error('review_layout_binding');
  return row;
}
function receiptColumnAt_(logical,m=receiptColumnLayout_()) {
  const key=({98:'purpose',99:'date',100:'merchant',101:'amount'})[logical]??logical;
  const i=m.fields.findIndex(f=>f[1]===key);
  if(i<0)throw Error('review_layout_field');
  const at='INDEX($'+(i+1)+':$'+(i+1)+',1,COLUMN())';
  return key==='purpose'?'SWITCH('+at+','+Object.entries(m.purpose_labels).map(([code,label])=>JSON.stringify(label)+','+JSON.stringify(code)).join(',')+',"")':at;
}
function receiptColumnTotals_(e,m=receiptColumnLayout_()) {
  const compact=m.max_items>40;
  const at=compact?n=>{
    const key=({98:'purpose',99:'date',100:'merchant',101:'amount'})[n]??n;
    if(key==='purpose')return receiptColumnAt_(n,m);
    const r=m.fields.findIndex(f=>f[1]===key);
    if(r<0)throw Error('review_layout_field');
    return 'INDEX(v,'+(r+1)+')';
  }:n=>receiptColumnAt_(n,m);
  const terms=Array.from({length:m.max_items},(_,i)=>{
    const n=receiptColumnOffset_(i,m);
    return 'IF(AND('+at(n)+'<>"",'+at(n+7)+'="採用"),'+at(n+2)+',0)';
  });
  const sum=terms.join('+'),sumRef=compact?'itemsum':sum;let total='='+sumRef;
  if(e.kind==='legacy_manual') {
    // Preserve the exact historical eight-product printed-tax rule. New extra
    // slots cannot trigger an unapproved generalization of that rule.
    const legacy=receiptHostedManualTotalFormulas_(n=>at(n-1))[0].slice(1);
    const oldSum=terms.slice(0,m.legacy_items).join('+');
    const empty=Array.from({length:m.max_items-m.legacy_items},(_,j)=>{
      const n=receiptColumnOffset_(m.legacy_items+j,m);
      return 'AND('+at(n)+'="",'+at(n+1)+'="",'+at(n+2)+'="")';
    });
    total+='+'+'IF(AND('+empty.join(',')+'),('+legacy+')-('+oldSum+'),0)';
  }
  if(e.kind==='pdf_accounting') {
    const first=receiptColumnOffset_(0,m),major=compact?'ma':at(first+3),minor=compact?'mi':at(first+4),
      checks=[major+'<>""',minor+'<>""'],count=[];
    for(let i=0;i<m.max_items;i++) {
      const n=receiptColumnOffset_(i,m),a=at(n+2),blank=Array.from({length:8},(_,j)=>at(n+j)+'=""');
      count.push('IF('+at(n)+'<>"",1,0)');
      checks.push('OR(AND('+blank.join(',')+'),AND('+at(n)+'<>"",ISNUMBER('+a+'),MOD('+a+',1)=0,'+
        'OR(AND('+at(n+5)+'="商品",'+a+'>=0),AND('+at(n+5)+'="値引き",'+a+'<0)),'+
        at(n+7)+'="採用",OR('+at(n+6)+'="",'+at(n+6)+'="指定なし"),'+at(n+3)+'='+major+','+at(n+4)+'='+minor+'))');
    }
    checks.push('('+count.join('+')+')<'+m.max_items);
    total+='+'+receiptHostedPrintedTaxExtra_(n=>at(n-1),sumRef,checks,[at(1)+'="PDF明細"',at(98)+'="ACCOUNTING_POST"']);
  }
  const amount=e.schema==='receipt-review-b1'?at(3):'INDEX($6:$6,1,COLUMN())';
  const categoryBindings=compact && e.kind==='pdf_accounting'?',ma,'+at(receiptColumnOffset_(0,m)+3)+',mi,'+at(receiptColumnOffset_(0,m)+4):'';
  const difference='=IF('+amount+'="","",'+amount+'-'+at(4)+')';
  if(!compact)return [total,difference];
  const ref=/INDEX\(v,(\d+)\)/g;
  const body='itemsum,'+sum+categoryBindings+','+total.slice(1);
  const used=[...new Set(Array.from(body.matchAll(ref),hit=>Number(hit[1])))].sort((a,b)=>a-b);
  if(!used.length || used.some(r=>[4,5,6,'item_count'].includes(m.fields[r-1][1])))throw Error('receipt_formula_output_dependency');
  const pieces=[];
  for(const r of used) {
    const last=pieces.at(-1);
    if(last && !m.fields.slice(last[1],r-1).some(f=>[4,5,6,'item_count'].includes(f[1])))last[1]=r;
    else pieces.push([r,r]);
  }
  const views=pieces.map(([lo,hi])=>'INDEX($'+lo+':$'+hi+',0,COLUMN())');
  const vector=views.length===1?views[0]:'{'+views.join(';')+'}';
  const offsets=new Map();let index=1;
  for(const [lo,hi]of pieces)for(let r=lo;r<=hi;r++)offsets.set(r,index++);
  const compactTotal='=LET(v,'+vector+','+body.replaceAll(ref,(_,r)=>'INDEX(v,'+offsets.get(Number(r))+')')+')';
  const directDifference=difference.replaceAll(ref,(_,r)=>'INDEX($'+r+':$'+r+',1,COLUMN())');
  return [compactTotal,directDifference];
}
function receiptColumnResult_(e,tax,policy,m=receiptColumnLayout_()) {
  if(e.schema==='receipt-review-b1' && e.candidate_rows.length>m.max_items)
    return '="保留：商品数上限'+m.max_items+'件（欠落・集約・部分記帳なし）"';
  if(e.schema==='receipt-review-b1')return receiptReviewFormulas_(tax,policy,col=>{
    let n=0;for(const ch of col)n=n*26+ch.charCodeAt(0)-64;return receiptColumnAt_(n-1,m);
  })[2];
  return e.kind==='legacy_manual'?receiptHostedDraftResultFormula_(e,n=>receiptColumnAt_(n-1,m)):
    purposeReviewResultFormula_(e,n=>receiptColumnAt_(n-1,m));
}
function receiptColumnRead_(c,sheet,entries) {
  const m=receiptColumnLayout_(),height=m.fields.length,cells=new Map();
  const probe=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+'?prettyPrint=false&ranges='+encodeURIComponent("'確認'!A1:A1")+'&fields='+encodeURIComponent('spreadsheetId,sheets(properties,developerMetadata,rowGroups,columnGroups,protectedRanges)'),
    {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
  if(probe.getResponseCode()!==200)throw Error(receiptReviewReadDiagnostic_(probe));
  const info=JSON.parse(probe.getContentText()),bound=info.sheets?.[0],limit=bound?.properties?.gridProperties?.columnCount;
  const gridHeight=bound?.properties?.gridProperties?.rowCount;
  if(info.spreadsheetId!==c.spreadsheet_id || info.sheets?.length!==1 || bound.properties.sheetId!==sheet.getSheetId() || bound.properties.title!=='確認' ||
     !Number.isInteger(limit) || limit<2 || limit>2000 || !Number.isInteger(gridHeight) || gridHeight<height || gridHeight>2000)throw Error('review_layout_extent');
  let columnTags=[];
  function get(range,start,width,rows,readBindings=false) {
    const fields='spreadsheetId,sheets(properties(sheetId,title,gridProperties),data(startRow,startColumn,'+
      (readBindings?'columnMetadata(developerMetadata),':'')+'rowData(values(effectiveValue,userEnteredValue,dataValidation))))';
    // Hundreds of item dropdowns can make pretty JSON approach the response
    // limit even inside the existing cell bound. Preserve every field in a
    // compact response; do not change the read or mutation retry policy.
    const reply=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+'?prettyPrint=false&ranges='+encodeURIComponent(range)+'&fields='+encodeURIComponent(fields),
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(reply.getResponseCode()!==200)throw Error(receiptReviewReadDiagnostic_(reply));
    const b=JSON.parse(reply.getContentText()),s=b.sheets?.[0],data=s?.data?.[0];
    if(b.spreadsheetId!==c.spreadsheet_id || b.sheets?.length!==1 || s.properties?.sheetId!==sheet.getSheetId() ||
       s.properties.title!=='確認' || s.properties.gridProperties.columnCount!==limit ||
       !data || (data.startRow || 0)!==0 || (data.startColumn || 0)!==start || s.data.length!==1 ||
       (data.rowData || []).length>rows)throw Error('review_table_invalid');
    if(readBindings)columnTags=(data.columnMetadata || []).flatMap(col=>col.developerMetadata || []);
    return Array.from({length:rows},(_,r)=>Array.from({length:width},(_,j)=>{
      cells.set(r+':'+(start+j),data.rowData?.[r]?.values?.[j] || {});
      const v=data.rowData?.[r]?.values?.[j]?.effectiveValue || {},keys=Object.keys(v);
      if(!keys.length)return '';
      if(keys.length!==1 || !['stringValue','numberValue','boolValue'].includes(keys[0]))throw Error('review_cell_invalid');
      return v[keys[0]];
    }));
  }
  const headers=get("'確認'!A1:"+receiptReviewColumn_(limit)+'1',0,limit,1,true)[0];
  let end=headers.length;while(end>1 && headers[end-1]==='')end--;
  const matrix=Array.from({length:gridHeight},()=>[]),step=Math.floor(49000/gridHeight);
  for(let first=0;first<end;first+=step) {
    const width=Math.min(step,end-first),part=get("'確認'!"+receiptReviewColumn_(first+1)+'1:'+receiptReviewColumn_(first+width)+gridHeight,first,width,gridHeight);
    part.forEach((r,i)=>matrix[i].push(...r));
  }
  // Never silently omit an appended 41st product or another unclassified input.
  if(matrix.slice(height).some(row=>row.some(v=>v!=='')))throw Error('review_layout_unmapped_cells');
  matrix.splice(height);
  if(matrix.some((row,i)=>row[0]!==m.fields[i][0]))throw Error('review_layout_labels_changed');
  if(receiptCanonical_(matrix[0])!==receiptCanonical_(headers.slice(0,end)))throw Error('review_layout_concurrent_edit');
  const latest=new Map();entries.forEach(e=>latest.set(e.case_id,e));
  const caseTags=columnTags.filter(d=>d.metadataKey===REVIEW_COLUMN_METADATA);
  if((bound.developerMetadata || []).some(d=>d.metadataKey===REVIEW_COLUMN_METADATA) || caseTags.length!==latest.size ||
     caseTags.some(d=>!latest.has(d.metadataValue)))throw Error('review_layout_metadata_binding');
  const rows=[],seen=new Set(),bindings=new Map();
  for(let col=1;col<end;col++) {
    const values=matrix.map(r=>r[col]);
    if(values.every(v=>v==='')){rows.push(Array(m.width).fill(''));continue;}
    const e=latest.get(values[0]);
    if(!e || seen.has(e.case_id))throw Error('review_ui_duplicate_or_mismatch');
    const tags=caseTags.filter(d=>d.metadataValue===e.case_id);
    const location=tags[0]?.location?.dimensionRange;
    if(tags.length!==1 || !Number.isInteger(tags[0].metadataId) || tags[0].metadataId<=0 || tags[0].visibility!=='DOCUMENT' ||
       tags[0].location?.locationType!=='COLUMN' || location?.sheetId!==sheet.getSheetId() || location.dimension!=='COLUMNS' || location.startIndex!==col || location.endIndex!==col+1)
      throw Error('review_layout_metadata_binding');
    bindings.set(e.case_id,tags[0].metadataId);
    seen.add(e.case_id);rows.push(receiptColumnFrom_(values,e,m));
  }
  if([...latest.keys()].some(k=>!seen.has(k)))throw Error('review_ui_case_missing');
  rows.columnBindings=bindings;rows.columnTags=caseTags;rows.gridColumns=limit;rows.columnCells=cells;rows.sheetStructure=bound;
  return rows;
}
function receiptColumnFilteredWrite_(c,data,valueInputOption) {
  if(!data.length)return;
  const reply=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+'/values:batchUpdateByDataFilter',
    {method:'post',contentType:'application/json',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()},
     payload:JSON.stringify({valueInputOption,data})});
  if(reply.getResponseCode()!==200)throw Error('review_write_unknown');
  const expected=data.reduce((n,r)=>n+r.values.filter(v=>v[0]!==null).length,0),result=JSON.parse(reply.getContentText());
  if(result.spreadsheetId!==c.spreadsheet_id || result.totalUpdatedCells!==expected)throw Error('review_write_unknown');
}
function receiptColumnVerifyControls_(ss,base) {
  const c=receiptReviewConfig_(),sheet=ss.getSheetByName('確認'),entries=receiptReviewCatalog_(base).entries,m=receiptColumnLayout_();
  const rows=receiptColumnRead_(c,sheet,entries),latest=new Map(entries.map(e=>[e.case_id,e]));
  for(let i=0;i<rows.length;i++) {
    const row=rows[i];if(!row[0])continue;
    const e=latest.get(row[0]),control=rows.columnCells.get((m.register_row-1)+':'+(i+1));
    const held=e.hold_reason;
    const expected=held?undefined:{condition:{type:'BOOLEAN',values:[{userEnteredValue:'register:'+e.request_id},{userEnteredValue:'ready:'+e.request_id}]},strict:true};
    const resultRow=m.fields.findIndex(f=>f[1]===6);
    const formula=rows.columnCells.get(resultRow+':'+(i+1))?.userEnteredValue?.formulaValue;
    if(receiptCanonical_(control?.dataValidation || null)!==receiptCanonical_(expected || null) ||
       formula!==receiptColumnResult_(e,!!ss.getSheetByName('_receipt_tax_corrections'),!!ss.getSheetByName('_receipt_policy_reviews'),m))
      throw Error('review_layout_controls_unconfirmed');
  }
  return rows;
}
function receiptColumnPorts_(c,base,ss) {
  const sheet=ss.getSheetByName('確認'),m=receiptColumnLayout_();let last=null;
  const read=()=>receiptColumnRead_(c,sheet,receiptReviewCatalog_(base).entries);
  return {...base,uiWidth:()=>m.width,uiLayout:()=>({ui_layout:m.schema,layout_digest:m.digest}),
    readUI:()=>{last=read();return last.map(r=>r.slice());},
    write:changes=>{
      const uiChanges=changes.filter(x=>x.tab==='確認');
      if(!uiChanges.length)return base.write(changes);
      if(!last)throw Error('review_layout_fresh_read_required');
      const before=last,fresh=read(),strip=rows=>rows.map(r=>r.filter((_,i)=>![4,5,6].includes(i)));
      if(receiptCanonical_(strip(before))!==receiptCanonical_(strip(fresh)))throw Error('review_layout_concurrent_edit');
      const entries=receiptReviewCatalog_(base).entries.slice();
      for(const x of changes)if(x.tab===REVIEW_CASE_TAB && (x.column || 0)===0 && x.values.length===7)
        entries.push(receiptReviewCase_(JSON.parse(x.values[4])));
      const updates=new Map();
      for(const x of uiChanges) {
        const index=x.row-2;
        if(!Number.isInteger(index) || index<0 || index>=999 || index>fresh.length)throw Error('review_range_invalid');
        const update=updates.get(index) || {row:(fresh[index] || Array(m.width).fill('')).slice(),changed:new Set()};
        update.row.splice(x.column || 0,x.values.length,...x.values);
        for(let j=0;j<x.values.length;j++)update.changed.add((x.column || 0)+j);
        updates.set(index,update);
      }
      const requests=changes.filter(x=>x.tab!=='確認').map(x=>receiptReviewWriteRequest_(x,ss));
      const filtered=[];
      for(const [index,update] of updates) {
        const value=update.row;
        const e=entries.find(e=>e.case_id===value[0] && e.request_id===value[93]);
        if(!e)throw Error('review_layout_binding');
        const row=receiptColumnExpand_(value,e),column=receiptColumnTo_(row,e);
        if(index>=fresh.length) {
          // Insertion+tag+initial values are one atomic batch: even if a human
          // moves columns after our read, this writes only the NEW empty column.
          requests.push({insertDimension:{range:{sheetId:sheet.getSheetId(),dimension:'COLUMNS',startIndex:index+1,endIndex:index+2},inheritFromBefore:false}},
            {createDeveloperMetadata:{developerMetadata:{metadataKey:REVIEW_COLUMN_METADATA,metadataValue:e.case_id,visibility:'DOCUMENT',
              location:{dimensionRange:{sheetId:sheet.getSheetId(),dimension:'COLUMNS',startIndex:index+1,endIndex:index+2}}}}},
            {updateCells:{range:{sheetId:sheet.getSheetId(),startRowIndex:0,endRowIndex:m.fields.length,startColumnIndex:index+1,endColumnIndex:index+2},
              rows:column.map(v=>({values:[{userEnteredValue:receiptColumnLiteral_(v)}]})),fields:'userEnteredValue'}});
          requests.push(...receiptColumnCaseStyleRequests_(sheet.getSheetId(),index+1,index+2),
            ...receiptColumnGroups_(sheet.getSheetId(),[...fresh,row],false));
          if(row[2]) {
            const original=m.fields.findIndex(f=>f[1]===2);
            requests.push({updateCells:{range:{sheetId:sheet.getSheetId(),startRowIndex:original,endRowIndex:original+1,startColumnIndex:index+1,endColumnIndex:index+2},
              rows:[{values:[{userEnteredFormat:{textFormat:{link:{uri:row[2]}}}}]}],fields:'userEnteredFormat.textFormat.link'}});
          }
        } else {
          const metadataId=fresh.columnBindings.get(e.case_id);
          if(!metadataId)throw Error('review_layout_metadata_binding');
          const values=m.fields.map(([,key],r)=>{
            const logical=key==='purpose'?98:key==='date'?99:key==='merchant'?100:key==='amount'?(e.schema==='receipt-review-b1'?3:101):key;
            return [update.changed.has(logical)?column[r]:null];
          });
          filtered.push({dataFilter:{developerMetadataLookup:{metadataId}},majorDimension:'ROWS',values});
        }
      }
      if(requests.length)receiptReviewSendRequests_(requests,c);
      receiptColumnFilteredWrite_(c,filtered,'RAW');
      last=null;
    },
    decorate:(number,e)=>receiptColumnDecorate_(ss,number,e,base),
    updateWarning:()=>receiptColumnUpdateWarning_(ss,base)
  };
}
function receiptColumnLiteral_(v) {
  if(typeof v==='boolean')return {boolValue:v};
  if(typeof v==='number' && Number.isFinite(v))return {numberValue:v};
  if(typeof v==='string')return {stringValue:v};
  throw Error('review_cell_invalid');
}
function receiptColumnEditable_(e,registered=false,m=receiptColumnLayout_()) {
  if(registered || e.hold_reason || e.schema==='receipt-review-b1' && e.candidate_rows.length>m.max_items)return new Set();
  const out=new Set([7,8]);
  if(e.schema==='receipt-review-b1')out.add(103);
  if(e.schema==='receipt-review-b1' || ['legacy_manual','pdf_accounting'].includes(e.kind)) {
    for(let i=0;i<m.max_items;i++)for(let j=0;j<8;j++)out.add(receiptColumnOffset_(i,m)+j);
    if(e.kind!=='pdf_accounting')out.add(96);
  }
  if(e.schema===PURPOSE_SCHEMA)for(const key of PURPOSE_KINDS[e.kind][3])out.add(98+PURPOSE_FIELDS.indexOf(key));
  return out;
}
function receiptColumnWarningMask_(sheetId,rows,entries,requests) {
  const m=receiptColumnLayout_(),latest=new Map(entries.map(e=>[e.case_id,e])),registered=new Set(requests.slice(1).map(r=>r[0])),ranges=[];
  rows.forEach((row,index)=>{
    if(!row[0])return;
    const e=latest.get(row[0]),editable=receiptColumnEditable_(e,registered.has(e.request_id),m);
    let start=null;
    m.fields.forEach(([,key],r)=>{
      const logical=key==='purpose'?98:key==='date'?99:key==='merchant'?100:key==='amount'?(e.schema==='receipt-review-b1'?3:101):key;
      if(editable.has(logical)){if(start===null)start=r;}
      else if(start!==null){ranges.push({sheetId,startRowIndex:start,endRowIndex:r,startColumnIndex:index+1,endColumnIndex:index+2});start=null;}
    });
    if(start!==null)ranges.push({sheetId,startRowIndex:start,endRowIndex:m.fields.length,startColumnIndex:index+1,endColumnIndex:index+2});
  });
  return ranges;
}
function receiptColumnUpdateWarning_(ss,base,observed=null) {
  // Cosmetic maintenance AFTER durable input/readback. Warnings never grant
  // authority, exclude human edits, release a fence, or gate CORE/accounting.
  // No retry in this execution, even if the warning-only reply is lost.
  try {
    const c=receiptReviewConfig_(),sheet=ss.getSheetByName('確認');
    let entries;
    const before=observed || receiptColumnRead_(c,sheet,entries=receiptReviewCatalog_(base).entries);
    const protections=before.sheetStructure.protectedRanges || [],description='KakeiboAI 確認: 固定項目・原本・計算結果の誤編集警告';
    const managed=protections.filter(p=>p.description===description);
    if(!managed.length)return 'absent'; // Never silently install a new rule.
    entries=entries || receiptReviewCatalog_(base).entries;
    const requests=receiptReviewRequests_(base,entries);
    const rule=managed[0];
    if(managed.length!==1 || rule.warningOnly!==true || !Number.isInteger(rule.protectedRangeId) || rule.protectedRangeId<=0 ||
       receiptCanonical_(rule.range)!==receiptCanonical_({sheetId:sheet.getSheetId()}))throw Error('review_warning_rule_unbound');
    const mask=receiptColumnWarningMask_(sheet.getSheetId(),before,entries,requests);
    if(receiptCanonical_(rule.unprotectedRanges || [])===receiptCanonical_(mask))return 'verified';
    receiptReviewSendRequests_([{updateProtectedRange:{protectedRange:{protectedRangeId:rule.protectedRangeId,unprotectedRanges:mask},fields:'unprotectedRanges'}}],c);
    const after=receiptColumnRead_(c,sheet,entries),inputs=rows=>rows.map(r=>r.filter((_,i)=>![4,5,6].includes(i)));
    const expected=protections.map(p=>p.protectedRangeId===rule.protectedRangeId?{...p,unprotectedRanges:mask}:p);
    const normalize=rules=>rules.map(p=>({...p,unprotectedRanges:p.unprotectedRanges || []})); // Google omits empty repeated fields.
    if(receiptCanonical_(normalize(after.sheetStructure.protectedRanges || []))!==receiptCanonical_(normalize(expected)) ||
       receiptCanonical_(inputs(before))!==receiptCanonical_(inputs(after)) ||
       receiptCanonical_(requests)!==receiptCanonical_(receiptReviewRequests_(base,entries)))throw Error('review_warning_readback_unconfirmed');
    return 'verified';
  } catch(_) {
    // No owner values, ranges, original links or exception message in logs.
    try {console.warn(JSON.stringify({event:'review_input_warning_unconfirmed'}));}catch(_) {}
    return 'unconfirmed';
  }
}
function receiptColumnStyleRequests_(sheetId,columns,m=receiptColumnLayout_()) {
  const range=(r,end= r+1)=>({sheetId,startRowIndex:r,endRowIndex:end,startColumnIndex:0,endColumnIndex:columns});
  const requests=[{updateSheetProperties:{properties:{sheetId,gridProperties:{frozenRowCount:m.frozen_rows,frozenColumnCount:1}},fields:'gridProperties.frozenRowCount,gridProperties.frozenColumnCount'}},
    {repeatCell:{range:range(0,m.fields.length),cell:{userEnteredFormat:{backgroundColor:{red:.95,green:.96,blue:.97},textFormat:{fontSize:m.font_size,fontFamily:'Meiryo'},wrapStrategy:'WRAP',verticalAlignment:'TOP'}},
      fields:'userEnteredFormat.backgroundColor,userEnteredFormat.textFormat.fontSize,userEnteredFormat.textFormat.fontFamily,userEnteredFormat.wrapStrategy,userEnteredFormat.verticalAlignment'}},
    {updateDimensionProperties:{range:{sheetId,dimension:'COLUMNS',startIndex:0,endIndex:1},properties:{pixelSize:m.label_width},fields:'pixelSize'}},
    {updateDimensionProperties:{range:{sheetId,dimension:'COLUMNS',startIndex:1,endIndex:columns},properties:{pixelSize:m.case_width,hiddenByUser:false},fields:'pixelSize,hiddenByUser'}},
    {updateDimensionProperties:{range:{sheetId,dimension:'ROWS',startIndex:0,endIndex:m.fields.length},properties:{pixelSize:34,hiddenByUser:false},fields:'pixelSize,hiddenByUser'}}];
  m.fields.forEach(([label,key],i)=>{
    const heading=typeof key==='string' && (key.startsWith('heading:') || key==='section');
    if(heading)requests.push({repeatCell:{range:range(i),cell:{userEnteredFormat:{backgroundColor:{red:.16,green:.25,blue:.36},textFormat:{bold:true,foregroundColor:{red:1,green:1,blue:1},fontSize:11}}},fields:'userEnteredFormat.backgroundColor,userEnteredFormat.textFormat'}});
    if(typeof key==='string' && key.startsWith('heading:')) {
      const odd=Number(key.split(':')[1])%2===0;
      requests.push({repeatCell:{range:range(i+1,i+9),cell:{userEnteredFormat:{backgroundColor:odd?{red:.92,green:.96,blue:.99}:{red:.96,green:.95,blue:.91}}},fields:'userEnteredFormat.backgroundColor'}},
        {updateBorders:{range:range(i,i+9),top:{style:'SOLID_THICK',color:{red:.3,green:.4,blue:.5}},bottom:{style:'SOLID_THICK',color:{red:.3,green:.4,blue:.5}}}});
    }
    if(key===6 || key===7 || key===105 || key==='legend')requests.push({updateDimensionProperties:{range:{sheetId,dimension:'ROWS',startIndex:i,endIndex:i+1},properties:{pixelSize:key===6?96:72},fields:'pixelSize'}});
    if(key===0 || key==='merchant' || Number.isInteger(key) && (key>=9 && key<81 && (key-9)%9===0 || key>=112 && (key-112)%9===0))
      requests.push({updateDimensionProperties:{range:{sheetId,dimension:'ROWS',startIndex:i,endIndex:i+1},properties:{pixelSize:48},fields:'pixelSize'}});
    if(key===97 || Number.isInteger(key) && (key>=81 && key<=95 || key>=9 && key<81 && (key-9)%9===8 || key>=112 && (key-112)%9===8) || key==='layout')
      requests.push({updateDimensionProperties:{range:{sheetId,dimension:'ROWS',startIndex:i,endIndex:i+1},properties:{hiddenByUser:true},fields:'hiddenByUser'}});
  });
  return requests;
}
function receiptColumnCaseStyleRequests_(sheetId,start,end) {
  // Reuse cutover typography/headings/borders, restricted to these case columns.
  // Never copy another case's validation UUID, link, values or input colours.
  const result=[];
  for(const source of receiptColumnStyleRequests_(sheetId,end)) {
    const request=JSON.parse(JSON.stringify(source));
    if(request.updateDimensionProperties) {
      const r=request.updateDimensionProperties.range;
      if(r.dimension!=='COLUMNS' || r.startIndex!==1)continue;
      r.startIndex=start;r.endIndex=end;result.push(request);continue;
    }
    const value=request.repeatCell || request.updateBorders;if(!value)continue;
    value.range.startColumnIndex=start;value.range.endColumnIndex=end;
    if(request.repeatCell) {
      const f=request.repeatCell;
      if(f.fields==='userEnteredFormat.backgroundColor')continue;
      if(f.range.endRowIndex-f.range.startRowIndex>1) {
        delete f.cell.userEnteredFormat.backgroundColor;
        f.fields=f.fields.split(',').filter(x=>x!=='userEnteredFormat.backgroundColor').join(',');
      }
    }
    result.push(request);
  }
  return result;
}
function receiptColumnRepairNativePresentation_(c,ports,entries) {
  const plan=receiptReviewSharedPlan_(c);if(!plan || !receiptColumnActive_())return;
  const ss=SpreadsheetApp.openById(c.spreadsheet_id),sheet=ss.getSheetByName('確認');
  const before=receiptColumnRead_(c,sheet,entries),ids=new Set([...plan.plan.bindings,...(plan.plan.owned_bindings || [])].map(b=>b.metadata.id));
  const latest=new Map(entries.map(e=>[e.case_id,e])),indices=[];
  before.forEach((row,index)=>{
    const e=latest.get(row[0]);
    if(e?.schema===PURPOSE_SCHEMA && (['medical','intake'].includes(e.kind) || e.kind.startsWith('pdf_')) && ids.has(e.source?.source_id))indices.push(index+1);
  });
  if(!indices.length)return;
  const requests=[];let start=indices[0],end=start+1;
  for(const index of indices.slice(1)) {
    if(index===end){end++;continue;}
    requests.push(...receiptColumnCaseStyleRequests_(sheet.getSheetId(),start,end));start=index;end=index+1;
  }
  requests.push(...receiptColumnCaseStyleRequests_(sheet.getSheetId(),start,end),...receiptColumnGroups_(sheet.getSheetId(),before,false));
  const props=PropertiesService.getScriptProperties();props.setProperty(REVIEW_STOP,'presentation_unconfirmed');
  receiptReviewSendRequests_(requests,c);
  if(receiptCanonical_(receiptColumnRead_(c,sheet,entries))!==receiptCanonical_(before))throw Error('review_presentation_readback_unknown');
  props.deleteProperty(REVIEW_STOP);
}
function receiptColumnGroups_(sheetId,rows,create=false,m=receiptColumnLayout_()) {
  const requests=[];
  let used=0;
  for(const row of rows)for(let i=m.legacy_items;i<m.max_items;i++) {
    const values=row.slice(receiptColumnOffset_(i,m),receiptColumnOffset_(i,m)+9);
    if(values.slice(0,5).some(v=>v!=='') || !['','商品'].includes(values[5]) || !['','指定なし'].includes(values[6]) || !['','採用'].includes(values[7]))used=Math.max(used,i+1);
  }
  for(let start=m.legacy_items;start<m.max_items;start+=m.legacy_items) {
    const end=Math.min(start+m.legacy_items,m.max_items);
    const a=m.fields.findIndex(f=>f[1]==='heading:'+start),b=end===m.max_items?m.fields.findIndex(f=>f[1]===receiptColumnOffset_(0,m)+8):m.fields.findIndex(f=>f[1]==='heading:'+end);
    // Google merges adjacent sibling groups. Leave the first product heading
    // visible as a separator; never omit any of that product's input fields.
    const range={sheetId,dimension:'ROWS',startIndex:a+1,endIndex:b};
    if(create)requests.push({addDimensionGroup:{range}});
    // Existing groups are expanded when a new case needs them, never folded
    // over somebody else's draft. Initial folding considers ALL case columns.
    if(create || used>start)requests.push({updateDimensionGroup:{dimensionGroup:{range,depth:1,collapsed:create && used<=start},fields:'collapsed'}});
  }
  return requests;
}
function receiptColumnLinkRequests_(sheetId,target) {
  const requests=[];
  target.forEach((row,r)=>row.forEach((cell,col)=>{
    const link=cell.userEnteredFormat?.textFormat?.link;
    if(!link)return;
    // Value/run updates can discard a cell-level link in Google. Reapply its
    // archived format after all value/run/style work in the SAME atomic batch.
    if((cell.textFormatRuns || []).length || (cell.chipRuns || []).length)throw Error('column_cutover_mixed_link_mapping');
    requests.push({updateCells:{range:{sheetId,startRowIndex:r,endRowIndex:r+1,startColumnIndex:col,endColumnIndex:col+1},
      rows:[{values:[{userEnteredFormat:{textFormat:{link}}}]}],fields:'userEnteredFormat.textFormat.link'}});
  }));
  return requests;
}
function receiptColumnValidationOwned_(rule) {
  if(!rule)return null;
  return Object.fromEntries(['condition','strict','showCustomUi'].filter(key=>Object.hasOwn(rule,key)).map(key=>[key,rule[key]]));
}
function receiptColumnDecorate_(ss,number,e,base,verify=true,shared=null) {
  const m=receiptColumnLayout_(),sheet=ss.getSheetByName('確認'),c=receiptReviewConfig_();
  const rows=shared?shared.rows:receiptColumnRead_(c,sheet,receiptReviewCatalog_(base).entries),index=rows.findIndex(row=>row[0]===e.case_id && row[93]===e.request_id);
  if(index<0)throw Error('review_layout_binding');
  const col=index+1,metadataId=rows.columnBindings.get(e.case_id),formulaValues=m.fields.map(()=>[null]);
  const capacity=shared?.capacityOnly===true;
  const refreshing=shared?.refreshCaseIds?.has(e.case_id)===true;
  const promoted=capacity && e.schema==='receipt-review-b1' && e.candidate_rows.length>40 && e.candidate_rows.length<=100;
  const registered=shared?shared.registered.has(e.request_id):base.readRequests().slice(1).some(r=>r[0]===e.request_id),editable=receiptColumnEditable_(e,registered,m),requests=capacity?[]:[
    {updateDimensionProperties:{range:{sheetId:sheet.getSheetId(),dimension:'COLUMNS',startIndex:col,endIndex:col+1},properties:{hiddenByUser:false},fields:'hiddenByUser'}}];
  const cell=(r)=>({sheetId:sheet.getSheetId(),startRowIndex:r,endRowIndex:r+1,startColumnIndex:col,endColumnIndex:col+1});
  const rule=values=>({condition:{type:'ONE_OF_LIST',values:values.map(userEnteredValue=>({userEnteredValue}))},strict:true,showCustomUi:true});
  m.fields.forEach(([,key],r)=>{
    const logical=key==='purpose'?98:key==='date'?99:key==='merchant'?100:key==='amount'?(e.schema==='receipt-review-b1'?3:101):key;
    if(typeof key==='string' && ['section','layout'].includes(key) || typeof key==='string' && key.startsWith('heading:'))return;
    const product=Number.isInteger(logical)?logical>=9 && logical<81?Math.floor((logical-9)/9):logical>=m.prefix_width?m.legacy_items+Math.floor((logical-m.prefix_width)/9):-1:-1;
    const inserted=r>=388 && r<928 || r>=968 && r<1028;
    if(refreshing && !editable.has(logical))return;
    const promotedField=(promoted && !inserted || refreshing) && editable.has(logical);
    const oldTarget=capacity && !promotedField && r<388 && product>=0 && logical-receiptColumnOffset_(product,m)===6 && editable.has(logical);
    if(capacity && !inserted && !oldTarget && !promotedField)return;
    if(oldTarget) {
      const previous={condition:{type:'ONE_OF_LIST',values:['指定なし',...Array.from({length:40},(_,n)=>'商品'+(n+1))].map(userEnteredValue=>({userEnteredValue}))},strict:true,showCustomUi:true};
      const observed=rows.columnCells.get(r+':'+col)?.dataValidation;
      if(receiptCanonical_(receiptColumnValidationOwned_(observed))!==receiptCanonical_(previous))return; // Preserve an owner's custom validation.
    }
    let color=editable.has(logical)?product>=0 && product%2?{red:1,green:.94,blue:.83}:{red:1,green:.97,blue:.83}:key===6?{red:.86,green:.95,blue:.88}:key===4 || key===5?{red:.87,green:.94,blue:1}:{red:.94,green:.95,blue:.96};
    let fields=oldTarget?'dataValidation':'userEnteredFormat.backgroundColor,dataValidation';
    const value=oldTarget?{}:{userEnteredFormat:{backgroundColor:color}}; // Preserve all existing cell notes.
    // Keep the opaque ready/register UUID inside a checkbox even when an
    // over-capacity general case is grey. Capture still denies every request.
    if(logical===8 && !e.hold_reason)
      value.dataValidation={condition:{type:'BOOLEAN',values:[{userEnteredValue:'register:'+e.request_id},{userEnteredValue:'ready:'+e.request_id}]},strict:true};
    if(editable.has(logical)) {
      if(logical===96)value.dataValidation=rule(['税込','税別','不明']);
      if(logical===110)value.dataValidation=rule(e.kind==='intake'?['一般（非医療）','医療','給与','対象外','判断不可']:
        e.kind==='pdf_metadata'?['一般（非医療）','医療','給与','判断不可']:['一般（非医療）','医療','判断不可']);
      if(logical===102)value.dataValidation=rule(e.categories);
      if(logical===107 && e.choices.length)value.dataValidation=rule(e.choices);
      if(product>=0 && product<m.max_items) {
        const j=logical-receiptColumnOffset_(product,m);
        if(j===3)value.dataValidation=rule([...new Set(e.categories.map(c=>Array.isArray(c)?c[0]:c.split('｜')[0]))]);
        if(j===4)value.dataValidation=rule([...new Set(e.categories.map(c=>Array.isArray(c)?c[1]:c.split('｜')[1]))]);
        if(j===5)value.dataValidation=rule(['商品','外税','値引き']);
        if(j===6)value.dataValidation=rule(['指定なし',...Array.from({length:m.max_items},(_,n)=>'商品'+(n+1))]);
        if(j===7)value.dataValidation=rule(['採用','除外']);
      }
    }
    if(promotedField && logical!==8) {
      const existing=rows.columnCells.get(r+':'+col)?.dataValidation;
      const priorTarget={condition:{type:'ONE_OF_LIST',values:['指定なし',...Array.from({length:40},(_,n)=>'商品'+(n+1))].map(userEnteredValue=>({userEnteredValue}))},strict:true,showCustomUi:true};
      const generatedTarget=product>=0 && logical-receiptColumnOffset_(product,m)===6 && receiptCanonical_(receiptColumnValidationOwned_(existing))===receiptCanonical_(priorTarget);
      if(existing && !generatedTarget)value.dataValidation=existing; // Keep an owner's custom rule verbatim.
    }
    if(refreshing) {
      const prior=rows.columnCells.get(r+':'+col)?.userEnteredFormat || {},grey={red:.94,green:.95,blue:.96},
        generated=v=>v && receiptCapacityColorEqual_(v,grey),
        style=prior.backgroundColorStyle;
      if((prior.backgroundColor && !generated(prior.backgroundColor)) ||
         style && (!style.rgbColor || !generated(style.rgbColor))) {
        delete value.userEnteredFormat;fields='dataValidation';
      } else if(style) {
        value.userEnteredFormat.backgroundColorStyle={rgbColor:color};
        fields='userEnteredFormat.backgroundColor,userEnteredFormat.backgroundColorStyle,dataValidation';
      }
      if(value.userEnteredFormat) {
        value.userEnteredFormat={backgroundColorStyle:{rgbColor:color}};
        fields='userEnteredFormat.backgroundColorStyle,dataValidation';
      }
      if(value.dataValidation) {
        receiptCapacityValidationPatch_(rows.columnCells.get(r+':'+col)?.dataValidation,value.dataValidation);
        value.dataValidation=receiptColumnValidationOwned_(value.dataValidation);
        fields=fields.replace('dataValidation',receiptCapacityValidationMask_());
      }
    }
    requests.push({updateCells:{range:cell(r),rows:[{values:[value]}],fields}});
  });
  const putFormula=(logical,formula)=>{formulaValues[m.fields.findIndex(f=>f[1]===logical)]=[formula];};
  if(e.schema==='receipt-review-b1' || ['legacy_manual','pdf_accounting'].includes(e.kind)) {
    const totals=receiptColumnTotals_(e,m);putFormula(4,totals[0]);putFormula(5,totals[1]);
  }
  putFormula(6,receiptColumnResult_(e,!!ss.getSheetByName('_receipt_tax_corrections'),!!ss.getSheetByName('_receipt_policy_reviews'),m));
  {
    const terms=Array.from({length:m.max_items},(_,i)=>'N('+receiptColumnAt_(receiptColumnOffset_(i,m),m)+'<>"")');
    putFormula('item_count','=MAX('+(e.schema==='receipt-review-b1'?e.candidate_rows.length:0)+','+terms.join('+')+')');
  }
  if(!shared)requests.push(...receiptColumnGroups_(sheet.getSheetId(),rows,false));
  if(capacity)shared.decorationRequests.push(...requests);
  else receiptReviewSendRequests_(requests,c);
  // USER_ENTERED is restricted to trusted generated formulas, never owner text.
  // Column metadata follows a move between the read and this write.
  const formulaUpdate={dataFilter:{developerMetadataLookup:{metadataId}},majorDimension:'ROWS',values:formulaValues};
  if(shared)shared.formulaData.push(formulaUpdate);
  else receiptColumnFilteredWrite_(c,[formulaUpdate],'USER_ENTERED');
  // GridRange-only formatting/checkbox updates can race a human column move.
  // Keep the durable caller STOP unless every case's controls read back bound.
  if(verify) {
    const observed=receiptColumnVerifyControls_(ss,base);
    receiptColumnUpdateWarning_(ss,base,observed);
  }
}

/** Existing payment cell only; cosmetic failure never grants authority or blocks CORE. */
function receiptColumnRepairGeneralPayment_(c,ports,entries) {
  try {
    if(!receiptColumnActive_())return;
    const ss=SpreadsheetApp.openById(c.spreadsheet_id),sheet=ss.getSheetByName('確認');
    const before=receiptColumnRead_(c,sheet,entries),latest=new Map(entries.map(e=>[e.case_id,e]));
    const registered=new Set(receiptReviewRequests_(ports,entries).slice(1).map(r=>r[0]));
    const index=receiptColumnLayout_().fields.findIndex(f=>f[1]===103),requests=[];
    before.forEach((row,col)=>{
      const e=latest.get(row[0]);
      if(e?.schema==='receipt-review-b1' && receiptColumnEditable_(e,registered.has(e.request_id)).has(103))
        requests.push({repeatCell:{range:{sheetId:sheet.getSheetId(),startRowIndex:index,endRowIndex:index+1,startColumnIndex:col+1,endColumnIndex:col+2},
          cell:{userEnteredFormat:{backgroundColor:{red:1,green:.97,blue:.83}}},fields:'userEnteredFormat.backgroundColor'}});
    });
    if(!requests.length)return;
    receiptReviewSendRequests_(requests,c);
    if(receiptCanonical_(receiptColumnRead_(c,sheet,entries))!==receiptCanonical_(before))throw Error('review_presentation_readback_unknown');
    receiptColumnUpdateWarning_(ss,ports);
  } catch(_) {try {console.warn(JSON.stringify({event:'review_payment_style_unconfirmed'}));}catch(_) {}}
}
