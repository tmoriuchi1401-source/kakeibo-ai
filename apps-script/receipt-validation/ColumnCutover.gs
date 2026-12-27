/** Separately approved OFF UI cutover. Existing owner, ScriptLock and Drive archive. */
const REVIEW_COLUMN_CELL_FIELDS=['userEnteredValue','userEnteredFormat','dataValidation','note','textFormatRuns','chipRuns'];
function receiptCapacityBackupReference_(ref,owner) {
  if(!purposeKeys_(ref,['file_id','folder_id','version','compressed_sha256','raw_sha256','compressed_bytes','raw_bytes','owner_email','sa_email']) ||
     ref.owner_email!==owner || typeof owner!=='string' || !owner || typeof ref.sa_email!=='string' || !ref.sa_email || owner===ref.sa_email ||
     !['file_id','folder_id'].every(k=>typeof ref[k]==='string' && /^[A-Za-z0-9_-]{10,150}$/.test(ref[k])) || ref.file_id===ref.folder_id ||
     typeof ref.version!=='string' || !/^[1-9][0-9]{0,19}$/.test(ref.version) ||
     !['compressed_sha256','raw_sha256'].every(k=>typeof ref[k]==='string' && /^[a-f0-9]{64}$/.test(ref[k])) ||
     !Number.isInteger(ref.compressed_bytes) || ref.compressed_bytes<=0 || ref.compressed_bytes>4194304 ||
     !Number.isInteger(ref.raw_bytes) || ref.raw_bytes<=0 || ref.raw_bytes>67108864)throw Error('receipt_capacity_backup_changed');
}
function receiptCapacityBackupMetadata_(value,ref) {
  const permissions=(value.permissions || []).filter(p=>!p.deleted).map(p=>[p.type??null,p.role??null,p.emailAddress??null]).sort();
  if(value.id!==ref.file_id || value.mimeType!=='application/gzip' || value.trashed!==false || value.size!==String(ref.compressed_bytes) ||
     value.version!==ref.version || value.sha256Checksum!==ref.compressed_sha256 || receiptCanonical_(value.parents)!==receiptCanonical_([ref.folder_id]) ||
     receiptCanonical_(value.owners)!==receiptCanonical_([{emailAddress:ref.owner_email}]) ||
     receiptCanonical_(permissions)!==receiptCanonical_([['user','owner',ref.owner_email],['user','writer',ref.sa_email]].sort()))throw Error('receipt_capacity_backup_changed');
}
function receiptCapacityJsonMember_(text,wanted) {
  // The backup producer writes canonical ASCII JSON. Hash its exact member
  // bytes: JSON.parse would erase the distinction between Python 1.0 and 1.
  // Structural scanning keeps braces/keys inside owner notes harmless.
  const quoted=start=>{let i=start+1;for(;i<text.length;i++){if(text[i]==='\\')i++;else if(text[i]==='"')return i+1;}throw Error('receipt_capacity_backup_json');};
  let i=1;
  while(i<text.length) {
    while(/\s/.test(text[i] || '') && i<text.length)i++;
    if(text[i]!== '"')break;
    const end=quoted(i),key=JSON.parse(text.slice(i,end));i=end;
    while(i<text.length && /\s/.test(text[i]))i++;
    if(text[i++]!==':')break;
    while(i<text.length && /\s/.test(text[i]))i++;
    const start=i;let depth=0;
    for(;i<text.length;i++) {
      const ch=text[i];
      if(ch==='"'){i=quoted(i)-1;continue;}
      if(ch==='{' || ch==='[')depth++;
      else if(ch==='}' || ch===']'){if(depth===0)break;depth--;}
      else if(ch===',' && depth===0)break;
    }
    if(key===wanted)return text.slice(start,i).trim();
    if(text[i]!==',')break;i++;
  }
  throw Error('receipt_capacity_backup_json');
}
function receiptCapacityBackupDecode_(bytes,ref) {
  receiptCapacityBackupReference_(ref,ref.owner_email);
  const hash=raw=>Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,raw).map(b=>('0'+((b+256)%256).toString(16)).slice(-2)).join('');
  const require=(value,stage)=>{if(!value)throw Error('receipt_capacity_backup_changed_'+stage);};
  require(Array.isArray(bytes) && bytes.length===ref.compressed_bytes && hash(bytes)===ref.compressed_sha256,'compressed');
  const n=bytes.length;
  require(n>=18 && (bytes[0]&255)===31 && (bytes[1]&255)===139 && (bytes[2]&255)===8 && bytes[3]===0 &&
    (((bytes[n-4]&255)+((bytes[n-3]&255)<<8)+((bytes[n-2]&255)<<16)+((bytes[n-1]&255)<<24))>>>0)===ref.raw_bytes,'gzip');
  // The producer's canonical JSON is ASCII, including escaped owner text.
  // Do not materialize the expanded archive as a JavaScript number array:
  // a 50 MiB archive otherwise retains hundreds of MiB before JSON parsing.
  receiptHostedTrace_('column_cutover','backup_decompress');
  const text=Utilities.ungzip(Utilities.newBlob(bytes,'application/gzip')).getDataAsString('UTF-8');
  require(text.length===ref.raw_bytes && /^[\x00-\x7f]*$/.test(text) && receiptSheetsHash_(text)===ref.raw_sha256,'raw');
  receiptHostedTrace_('column_cutover','backup_parse');
  const value=JSON.parse(text),source=value.source,r=value.record;
  require(purposeKeys_(value,['schema','source','catalog_rows','request_rows','record']) && value.schema==='receipt-review-capacity-backup-v1' &&
    purposeKeys_(r,['captured_at','source_digest','catalog_digest','requests_digest','financial_write_count','new_uuids']) &&
    r.financial_write_count===0 && r.new_uuids===0 && typeof r.captured_at==='string' && r.captured_at.length>0 && r.captured_at.length<=100 &&
    ['catalog_rows','request_rows'].every(k=>Array.isArray(value[k]) && value[k].length>0 && value[k].every(Array.isArray)) &&
    r.source_digest===receiptSheetsHash_(receiptCapacityJsonMember_(text,'source')) &&
    r.catalog_digest===receiptSheetsHash_(receiptCapacityJsonMember_(text,'catalog_rows')) &&
    r.requests_digest===receiptSheetsHash_(receiptCapacityJsonMember_(text,'request_rows')) &&
    purposeKeys_(source,['properties','sheet_metadata','row_metadata','column_metadata','cells']),'body');
  const p=source.properties,g=p.gridProperties,rows=g.rowCount,cols=g.columnCount;
  require(p.title==='確認' && Number.isInteger(p.sheetId) && p.sheetId>=0 && Number.isInteger(rows) && rows>=444 && rows<=1400 &&
    Number.isInteger(cols) && cols>=2 && cols<=512 && rows*cols<=750000 &&
    source.sheet_metadata && typeof source.sheet_metadata==='object' && !Array.isArray(source.sheet_metadata) &&
    Array.isArray(source.row_metadata) && source.row_metadata.length===rows && Array.isArray(source.column_metadata) && source.column_metadata.length===cols &&
    [...source.row_metadata,...source.column_metadata].every(v=>v && typeof v==='object' && !Array.isArray(v)) &&
    Array.isArray(source.cells) && source.cells.length<=750000,'dimensions');
  const cursor=Array(cols).fill(0);
  for(const request of source.cells) {
    require(purposeKeys_(request,['repeatCell']),'request');const b=request.repeatCell,region=b.range;
    require(purposeKeys_(b,['range','cell','fields']) && b.fields===REVIEW_COLUMN_CELL_FIELDS.join(',') &&
      b.cell && typeof b.cell==='object' && !Array.isArray(b.cell) && Object.keys(b.cell).every(k=>REVIEW_COLUMN_CELL_FIELDS.includes(k)) &&
      purposeKeys_(region,['sheetId','startRowIndex','endRowIndex','startColumnIndex','endColumnIndex']) && Object.values(region).every(Number.isInteger),'range');
    const col=region.startColumnIndex;
    require(region.sheetId===p.sheetId && col>=0 && col<cols && region.endColumnIndex===col+1 && region.startRowIndex===cursor[col] &&
      cursor[col]<region.endRowIndex && region.endRowIndex<=rows,'coverage');cursor[col]=region.endRowIndex;
  }
  require(cursor.every(v=>v===rows),'complete');
  receiptHostedTrace_('column_cutover','backup_verified');return value;
}
function receiptCapacityLoadBackup_(ref,c) {
  receiptCapacityBackupReference_(ref,c.owner_email);
  const url='https://www.googleapis.com/drive/v3/files/'+ref.file_id,options={method:'get',followRedirects:false,muteHttpExceptions:true,
    headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}},fields='id,mimeType,size,sha256Checksum,parents,version,owners(emailAddress),permissions(type,role,emailAddress,deleted),trashed';
  const metadata=()=>{
    const reply=UrlFetchApp.fetch(url+'?fields='+encodeURIComponent(fields),options);
    if(reply.getResponseCode()!==200)throw Error('receipt_capacity_backup_changed');
    const value=JSON.parse(reply.getContentText());receiptCapacityBackupMetadata_(value,ref);return value;
  };
  receiptHostedTrace_('column_cutover','backup_metadata');
  const before=metadata();receiptHostedTrace_('column_cutover','backup_download');
  const reply=UrlFetchApp.fetch(url+'?alt=media',options);
  if(reply.getResponseCode()!==200)throw Error('receipt_capacity_backup_changed');
  const value=receiptCapacityBackupDecode_(reply.getContent(),ref);
  if(receiptCanonical_(metadata())!==receiptCanonical_(before))throw Error('receipt_capacity_backup_changed');
  return value;
}
/** Pure capacity plan. Does not change the active manifest or Script properties. */
function receiptCapacityShiftRange_(source) {
  const r={...source};
  if(r.startRowIndex!==undefined){const v=r.startRowIndex;r.startRowIndex=v<388?v:v<428?v+540:v+600;}
  if(r.endRowIndex!==undefined){const v=r.endRowIndex;r.endRowIndex=v<=388?v:v<=428?v+540:v+600;}
  return r;
}
function receiptCapacityMetadataRequests_(before) {
  const s=before.sheet_metadata || {},sid=before.properties.sheetId,groups=s.rowGroups || [],remove=[],restore=[];
  const require=v=>{if(!v)throw Error('review_capacity_metadata_changed');};
  require(!['merges','charts','slicers','tables','conditionalFormats','bandedRanges','basicFilter','filterViews'].some(k=>s[k] &&
    (Array.isArray(s[k])?s[k].length:Object.keys(s[k]).length)));
  const expected=receiptColumnGroups_(sid,[],true,REVIEW_COLUMN_LAYOUT_V1).filter(r=>r.addDimensionGroup).map(r=>receiptCanonical_(r.addDimensionGroup.range));
  require(new Set(groups.map(g=>receiptCanonical_(g.range))).size===groups.length);
  for(const group of groups) {
    require(group.depth===1 && expected.includes(receiptCanonical_(group.range)) && typeof(group.collapsed??false)==='boolean');
    remove.push({deleteDimensionGroup:{range:group.range}});
    restore.push({addDimensionGroup:{range:group.range}},{updateDimensionGroup:{dimensionGroup:group,fields:'collapsed'}});
  }
  for(const guard of s.protectedRanges || []) {
    require(!guard.namedRangeId);
    const value={protectedRangeId:guard.protectedRangeId,range:receiptCapacityShiftRange_(guard.range)};
    if(guard.unprotectedRanges)value.unprotectedRanges=guard.unprotectedRanges.map(receiptCapacityShiftRange_);
    restore.push({updateProtectedRange:{protectedRange:value,fields:'range,unprotectedRanges'}});
  }
  if(before.row_metadata) {
    const rows=before.row_metadata;require(rows.length===before.properties.gridProperties.rowCount && rows.every(r=>!r.developerMetadata?.length));
    const values=rows.map(r=>Object.fromEntries(['pixelSize','hiddenByUser'].filter(k=>Object.prototype.hasOwnProperty.call(r,k)).map(k=>[k,r[k]])));
    for(const [low,high]of [[0,388],[388,428],[428,rows.length]]) {
      let start=low;
      while(start<high) {
        let end=start+1;while(end<high && receiptCanonical_(values[end])===receiptCanonical_(values[start]))end++;
        const mapped=receiptCapacityShiftRange_({startRowIndex:start,endRowIndex:end});
        restore.push({updateDimensionProperties:{range:{sheetId:sid,dimension:'ROWS',startIndex:mapped.startRowIndex,endIndex:mapped.endRowIndex},
          properties:values[start],fields:'pixelSize,hiddenByUser'}});start=end;
      }
    }
  }
  return {remove,restore};
}
/** Pure lossless compaction of disjoint literal-only initial cell updates. */
function receiptCapacityCompactInitial_(requests) {
  const fail=()=>{throw Error('receipt_capacity_initial_cells_changed');},out=[];
  let pending=[],counted=0;
  const flush=()=>{
    if(!pending.length)return;
    const rows=new Map();let sheetId=null;
    for(const request of pending) {
      const u=request.updateCells,r=u?.range;
      if(!purposeKeys_(request,['updateCells']) || !purposeKeys_(u,['range','rows','fields']) || u.fields!=='userEnteredValue' ||
         !purposeKeys_(r,['sheetId','startRowIndex','endRowIndex','startColumnIndex','endColumnIndex']) ||
         !Object.values(r).every(Number.isInteger) || r.sheetId<0 || r.startRowIndex<0 || r.endRowIndex>2000 ||
         r.startRowIndex>=r.endRowIndex || r.startColumnIndex<0 || r.endColumnIndex>512 ||
         r.endColumnIndex!==r.startColumnIndex+1 || !Array.isArray(u.rows) || u.rows.length>r.endRowIndex-r.startRowIndex ||
         sheetId!==null && sheetId!==r.sheetId)fail();
      sheetId=r.sheetId;
      for(let row=r.startRowIndex;row<r.endRowIndex;row++) {
        const data=u.rows[row-r.startRowIndex]===undefined?{}:u.rows[row-r.startRowIndex];
        if(!data || typeof data!=='object' || Array.isArray(data))fail();
        const values=data.values===undefined?[]:data.values;
        if(Object.keys(data).some(k=>k!=='values') || !Array.isArray(values) || values.length>1)fail();
        const cell=values.length?values[0]:{};
        if(!cell || typeof cell!=='object' || Array.isArray(cell))fail();
        const value=cell.userEnteredValue;
        if(Object.keys(cell).some(k=>k!=='userEnteredValue') || value!==undefined &&
           (!value || typeof value!=='object' || Array.isArray(value) ||
           (Object.keys(value).length!==1 || !Object.entries(value).every(([key,v])=>
             key==='stringValue' && typeof v==='string' || key==='boolValue' && typeof v==='boolean' ||
             key==='numberValue' && typeof v==='number' && Number.isFinite(v)))))fail();
        const columns=rows.get(row) || new Map();
        if(columns.has(r.startColumnIndex) || ++counted>750000)fail();
        columns.set(r.startColumnIndex,value?{userEnteredValue:{...value}}:{});rows.set(row,columns);
      }
    }
    const last=new Map();
    for(const [row,columns]of [...rows].sort((a,b)=>a[0]-b[0])) {
      const cells=[...columns].sort((a,b)=>a[0]-b[0]);let start=0;
      while(start<cells.length) {
        const col=cells[start][0];let end=start+1;
        while(end<cells.length && cells[end][0]===cells[end-1][0]+1)end++;
        const high=cells[end-1][0]+1,key=receiptCanonical_([sheetId,col,high]),previous=last.get(key),
          data={values:cells.slice(start,end).map(([,cell])=>cell)};
        if(previous && previous.updateCells.range.endRowIndex===row) {
          previous.updateCells.range.endRowIndex=row+1;previous.updateCells.rows.push(data);
        } else {
          const request={updateCells:{range:{sheetId,startRowIndex:row,endRowIndex:row+1,startColumnIndex:col,endColumnIndex:high},
            rows:[data],fields:'userEnteredValue'}};
          out.push(request);last.set(key,request);
        }
        start=end;
      }
    }
    pending=[];
  };
  if(!Array.isArray(requests) || requests.length>10000)fail();
  for(const request of requests) {
    if(!request || typeof request!=='object' || Array.isArray(request))fail();
    if(Object.prototype.hasOwnProperty.call(request,'updateCells'))pending.push(request);
    else {flush();out.push(request);}
  }
  flush();
  // Every literal/nonvalue payload occurs exactly once on both sides. The
  // differing JSON characters are ASCII field/range scaffolding only, so the
  // code-unit size comparison also preserves the UTF-8 size ordering.
  return out.length<=requests.length && JSON.stringify(out).length<=JSON.stringify(requests).length?out:requests;
}

function receiptCapacityPrepare_(before,entries) {
  const old=REVIEW_COLUMN_LAYOUT_V1,m=REVIEW_COLUMN_LAYOUT,p=before.properties,g=p.gridProperties,sid=p.sheetId,cells=before.cells;
  const require=(value,stage='cell')=>{if(!value)throw Error('review_capacity_preimage_changed_'+stage);};
  const metadata=receiptCapacityMetadataRequests_(before);
  const scalar=cell=>{
    const value=cell.effectiveValue || cell.userEnteredValue || {},keys=Object.keys(value);
    if(!keys.length)return '';
    require(keys.length===1 && ['stringValue','numberValue','boolValue'].includes(keys[0]));return value[keys[0]];
  };
  require(p.title==='確認' && Number.isInteger(g.rowCount) && g.rowCount>=444 && g.rowCount<=1400 &&
    Number.isInteger(g.columnCount) && g.columnCount>=2 && g.columnCount<=512 && (g.rowCount+600)*g.columnCount<=750000 &&
    cells.length===g.rowCount && cells.every(row=>row.length===g.columnCount),'bounds');
  require(old.fields.every(([label],i)=>scalar(cells[i][0])===label),'labels');
  require(cells.slice(old.fields.length).every(row=>row.every(cell=>!['userEnteredValue','note','chipRuns','textFormatRuns'].some(k=>cell[k] &&
    (typeof cell[k]!=='object' || Object.keys(cell[k]).length)))),'tail');
  const latest=new Map(entries.map(e=>[e.case_id,receiptReviewCase_(e)])),seen=new Set(),cases=[],added=[];
  const update=(start,end,col,values,sparse=false)=>({updateCells:{range:{sheetId:sid,startRowIndex:start,endRowIndex:end,startColumnIndex:col,endColumnIndex:col+1},
    rows:values.map(v=>sparse && v===''?{}:{values:[{userEnteredValue:receiptColumnLiteral_(v)}]}),fields:'userEnteredValue'}});
  for(let col=1;col<g.columnCount;col++) {
    const values=old.fields.map(([,key],i)=>{
      const cell=cells[i][col],formula=cell.userEnteredValue?.formulaValue;
      require(formula===undefined || [4,5,6,'item_count'].includes(key),'formula');
      return [4,5,6].includes(key) && formula!==undefined && !cell.effectiveValue?'':scalar(cell);
    });
    if(values.every(v=>v===''))continue;
    const e=latest.get(values[0]);require(e && !seen.has(e.case_id),'case');seen.add(e.case_id);
    const logical=receiptColumnFrom_(values,e,old),expanded=receiptColumnExpand_(logical,e,m),target=receiptColumnTo_(expanded,e,m);
    require(logical.every((v,i)=>i===6 || receiptCanonical_(v)===receiptCanonical_(expanded[i])),'expansion');
    for(const [start,end]of [[388,928],[968,1028]])
      if(target.slice(start,end).some(v=>v!==''))added.push(update(start,end,col,target.slice(start,end),true));
    for(const key of ['legend','section','item_count','layout']) {
      const row=m.fields.findIndex(f=>f[1]===key);added.push(update(row,row+1,col,[target[row]]));
    }
    cases.push({column:col,entry:e,logical,expanded});
  }
  require(seen.size===latest.size,'inventory');
  const labels=[];
  for(const [start,end]of [[388,928],[968,1028],[m.fields.length-1,m.fields.length]])
    labels.push(update(start,end,0,m.fields.slice(start,end).map(f=>f[0])));
  const requests=[...metadata.remove,{insertDimension:{range:{sheetId:sid,dimension:'ROWS',startIndex:388,endIndex:928},inheritFromBefore:true}},
    {insertDimension:{range:{sheetId:sid,dimension:'ROWS',startIndex:968,endIndex:1028},inheritFromBefore:true}},...labels,...added,...metadata.restore];
  return {cases,requests};
}
function receiptCapacityDecorationRequests_(requests,allowPromoted=false) {
  // Non-overlapping, single-cell generated decoration only. Merge identical
  // horizontal runs, then identical vertical runs; preserve the exact masks.
  // No owner values, UUIDs, notes or formulas can enter this compactor.
  if(typeof allowPromoted!=='boolean')throw Error('receipt_capacity_decoration_changed');
  const rows=new Map();
  for(const request of requests) {
    const u=request.updateCells,r=u?.range,cell=u?.rows?.[0]?.values?.[0];
    const logical=r && REVIEW_COLUMN_LAYOUT.fields[r.startRowIndex]?.[1];
    const target=Number.isInteger(logical) && (logical>=9 && logical<81?(logical-9)%9===6:logical>=112 && (logical-112)%9===6);
    const oldEditable=[7,8,96,103].includes(logical) || Number.isInteger(logical) && (logical>=9 && logical<81?(logical-9)%9<8:logical>=112 && logical<400 && (logical-112)%9<8);
    if(!purposeKeys_(request,['updateCells']) || !r || r.endRowIndex!==r.startRowIndex+1 || r.endColumnIndex!==r.startColumnIndex+1 ||
       !Object.values(r).every(Number.isInteger) || r.sheetId<0 || r.startColumnIndex<1 || r.endColumnIndex>512 ||
       !(u.fields==='dataValidation'?r.startRowIndex<388 && target:r.startRowIndex>=388 && r.startRowIndex<928 || r.startRowIndex>=968 && r.startRowIndex<1028 || allowPromoted && oldEditable) ||
       u.rows.length!==1 || u.rows[0].values.length!==1 || !['dataValidation','userEnteredFormat.backgroundColor,dataValidation'].includes(u.fields) ||
       !cell || Object.keys(cell).some(k=>!['userEnteredFormat','dataValidation'].includes(k)) ||
       cell.userEnteredFormat && Object.keys(cell.userEnteredFormat).some(k=>k!=='backgroundColor'))throw Error('receipt_capacity_decoration_changed');
    const key=receiptCanonical_([r.sheetId,r.startRowIndex,u.fields,cell]),value=rows.get(key) || {range:r,cell,fields:u.fields,cols:[]};
    if(value.cols.includes(r.startColumnIndex))throw Error('receipt_capacity_decoration_changed');
    value.cols.push(r.startColumnIndex);rows.set(key,value);
  }
  const horizontal=[];
  for(const value of rows.values()) {
    const cols=value.cols.sort((a,b)=>a-b);let start=cols[0],end=start+1;
    const put=()=>horizontal.push({repeatCell:{range:{...value.range,startColumnIndex:start,endColumnIndex:end},cell:value.cell,fields:value.fields}});
    for(const col of cols.slice(1)){if(col===end)end++;else{put();start=col;end=col+1;}}put();
  }
  horizontal.sort((a,b)=>a.repeatCell.range.startRowIndex-b.repeatCell.range.startRowIndex);
  const out=[],last=new Map();
  for(const request of horizontal) {
    const b=request.repeatCell,r=b.range,key=receiptCanonical_([r.sheetId,r.startColumnIndex,r.endColumnIndex,b.fields,b.cell]),prior=last.get(key);
    if(prior && prior.repeatCell.range.endRowIndex===r.startRowIndex)prior.repeatCell.range.endRowIndex=r.endRowIndex;
    else{out.push(request);last.set(key,request);}
  }
  return out;
}
function receiptCapacityStyleRequests_(sheetId,columns) {
  const out=[];
  for(const source of receiptColumnStyleRequests_(sheetId,columns,REVIEW_COLUMN_LAYOUT)) {
    const body=source.repeatCell || source.updateBorders || source.updateDimensionProperties;if(!body)continue;
    const r=body.range;if(r.dimension && r.dimension!=='ROWS')continue;
    const start=r.dimension?r.startIndex:r.startRowIndex,end=r.dimension?r.endIndex:r.endRowIndex;
    for(const [a,b]of [[388,928],[968,1028]]) {
      if(start>=b || end<=a)continue;
      const request=JSON.parse(JSON.stringify(source)),value=request.repeatCell || request.updateBorders || request.updateDimensionProperties;
      if(r.dimension){value.range.startIndex=Math.max(start,a);value.range.endIndex=Math.min(end,b);}
      else{value.range.startRowIndex=Math.max(start,a);value.range.endRowIndex=Math.min(end,b);}
      out.push(request);
    }
  }
  return out;
}
function receiptCapacityArchivePlan_(archive,spreadsheetId) {
  const source=archive.source,g=source.properties.gridProperties,old=REVIEW_COLUMN_LAYOUT_V1;
  const cells=Array.from({length:g.rowCount},()=>Array.from({length:g.columnCount},()=>({})));
  for(const request of source.cells) {
    const b=request.repeatCell,r=b.range;
    for(let row=r.startRowIndex;row<r.endRowIndex;row++)cells[row][r.startColumnIndex]={...b.cell};
  }
  const entries=archive.catalog_rows.slice(1).map(row=>JSON.parse(row[4])),latest=new Map(entries.map(e=>[e.case_id,e]));
  for(let col=1;col<g.columnCount;col++) {
    const id=cells[0][col].userEnteredValue?.stringValue;if(!id)continue;
    const e=latest.get(id);if(!e)throw Error('receipt_capacity_archive_case_changed');
    let count=0;
    for(let i=0;i<40;i++) {
      const row=old.fields.findIndex(f=>f[1]===receiptColumnOffset_(i,old)),value=cells[row][col].userEnteredValue || {};
      if((value.stringValue??value.numberValue??value.boolValue??'')!=='')count++;
    }
    old.fields.forEach(([,key],row)=>{
      const cell=cells[row][col];if(cell.userEnteredValue?.formulaValue===undefined)return;
      if([4,5,6].includes(key))cell.effectiveValue={stringValue:''};
      else if(key==='item_count')cell.effectiveValue={numberValue:Math.max(e.schema==='receipt-review-b1'?e.candidate_rows.length:0,count)};
      else throw Error('receipt_capacity_archive_formula_changed');
    });
  }
  const before={spreadsheet_id:spreadsheetId,properties:source.properties,sheet_metadata:source.sheet_metadata,
    row_metadata:source.row_metadata,column_metadata:source.column_metadata,cells};
  return {...receiptCapacityPrepare_(before,entries),before};
}
function receiptCapacityCasesDigest_(plan) {
  return receiptSheetsHash_(receiptCanonical_(plan.cases.map(c=>[c.column,c.entry.case_id,c.entry.request_id,c.logical.filter((_,i)=>![4,5,6].includes(i))])));
}
function receiptCapacityBatches_(items,kind) {
  if(!Array.isArray(items) || items.length>50000 || !['requests','formulas'].includes(kind))throw Error('receipt_capacity_batch_changed');
  const payload=values=>kind==='requests'?{requests:values}:{valueInputOption:'USER_ENTERED',data:values};
  const bytes=value=>Utilities.newBlob(JSON.stringify(value)).getBytes().length,base=bytes(payload([])),out=[];
  let batch=[],size=base;
  for(const item of items) {
    const length=bytes(item);if(length+base>2000000)throw Error('receipt_capacity_batch_changed');
    if(size+length+(batch.length?1:0)>2000000){out.push(batch);batch=[];size=base;}
    size+=length+(batch.length?1:0);batch.push(item);
  }
  if(batch.length)out.push(batch);return out;
}
/** One derived-only transaction, bounded by payload AND affected cells.
 * Large repeatCell regions cost server time even when their JSON is small.
 * The caller journals this exact new delta before sending; it never replays
 * a previous unknown batch. No literals, notes, structure or IDs are accepted.
 */
function receiptCapacityDerivedBatch_(requests) {
  if(!Array.isArray(requests) || requests.length>50000)throw Error('receipt_capacity_derived_batch');
  const out=[],limit=4096,bytes=1048576;let count=0,size=2;
  for(const request of requests) {
    const b=request.repeatCell,r=b?.range;
    if(!purposeKeys_(request,['repeatCell']) || !purposeKeys_(b,['range','cell','fields']) ||
       !purposeKeys_(r,['sheetId','startRowIndex','endRowIndex','startColumnIndex','endColumnIndex']) ||
       !Object.values(r).every(Number.isInteger) || r.sheetId<0 || r.startRowIndex<0 || r.endRowIndex>2000 ||
       r.startRowIndex>=r.endRowIndex || r.startColumnIndex<1 || r.endColumnIndex>512 || r.startColumnIndex>=r.endColumnIndex ||
       !['dataValidation','userEnteredFormat.backgroundColor,dataValidation',receiptCapacityValidationMask_(),
          'userEnteredFormat.backgroundColor,'+receiptCapacityValidationMask_(),'userEnteredFormat.backgroundColorStyle,dataValidation',
          'userEnteredFormat.backgroundColorStyle,'+receiptCapacityValidationMask_()].includes(b.fields) ||
       !b.cell || Object.keys(b.cell).some(k=>!['dataValidation','userEnteredFormat'].includes(k)) ||
       b.cell.userEnteredFormat && Object.keys(b.cell.userEnteredFormat).some(k=>!['backgroundColor','backgroundColorStyle'].includes(k)))throw Error('receipt_capacity_derived_batch');
    if(b.cell.userEnteredFormat?.backgroundColorStyle && (!b.fields.includes('userEnteredFormat.backgroundColorStyle') ||
       !purposeKeys_(b.cell.userEnteredFormat,['backgroundColorStyle']) || !purposeKeys_(b.cell.userEnteredFormat.backgroundColorStyle,['rgbColor'])))throw Error('receipt_capacity_derived_batch');
    const width=r.endColumnIndex-r.startColumnIndex;
    for(let start=r.startRowIndex;start<r.endRowIndex;) {
      const rows=Math.min(r.endRowIndex-start,Math.floor((limit-count)/width));
      if(!rows)return out;
      const part={repeatCell:{...b,range:{...r,startRowIndex:start,endRowIndex:start+rows}}};
      const length=Utilities.newBlob(JSON.stringify(part)).getBytes().length;
      if(length+2>bytes)throw Error('receipt_capacity_derived_batch');
      if(size+length+(out.length?1:0)>bytes)return out;
      out.push(part);size+=length+(out.length>1?1:0);count+=rows*width;start+=rows;
      if(count===limit)return out;
    }
  }
  return out;
}
function receiptCapacityColorEqual_(actual,generated) {
  if(!actual || !generated)return receiptCanonical_(actual??null)===receiptCanonical_(generated??null);
  // Sheets returns generated RGB channels quantized to 8 bits. This tolerance
  // applies ONLY to cosmetic generated background channels, never money/input.
  return Object.keys(actual).every(k=>['red','green','blue','alpha'].includes(k)) &&
    Object.keys(generated).every(k=>['red','green','blue','alpha'].includes(k)) &&
    ['red','green','blue'].every(k=>Math.abs((actual[k]??0)-(generated[k]??0))<1/255+1e-7) &&
    (actual.alpha??1)===(generated.alpha??1);
}
function receiptCapacityValidationMask_() {return 'dataValidation.condition,dataValidation.strict,dataValidation.showCustomUi';}
function receiptCapacityValidationPatch_(before,wanted) {
  if(wanted===undefined || wanted===null)return null;
  const keys=['condition','strict','showCustomUi'];
  if(typeof wanted!=='object' || Array.isArray(wanted) || Object.keys(wanted).some(k=>!keys.includes(k) &&
     (!before || !Object.hasOwn(before,k) || receiptCanonical_(wanted[k])!==receiptCanonical_(before[k]))))throw Error('receipt_capacity_validation_patch_changed');
  const value=before?JSON.parse(JSON.stringify(before)):{};
  for(const key of keys) {if(Object.hasOwn(wanted,key))value[key]=wanted[key];else delete value[key];}
  return value;
}
function receiptCapacityDerivedNext_(plan,fresh,archive,ss,ports) {
  const shared=receiptCapacityRows_(plan,plan.before,archive.request_rows),m=REVIEW_COLUMN_LAYOUT;
  for(const item of plan.cases)receiptColumnDecorate_(ss,0,item.entry,ports,false,shared);
  const pending=shared.decorationRequests.filter(request=>{
    const b=request.updateCells,r=b.range,wanted=b.rows[0].values[0],actual=fresh.before.cells[r.startRowIndex][r.startColumnIndex];
    if(receiptCanonical_(actual.dataValidation??null)!==receiptCanonical_(receiptCapacityValidationPatch_(actual.dataValidation,wanted.dataValidation)))return true;
    return b.fields!=='dataValidation' && !receiptCapacityColorEqual_(actual.userEnteredFormat?.backgroundColor,wanted.userEnteredFormat?.backgroundColor);
  });
  const requests=receiptCapacityDecorationRequests_(pending,true).map(request=>{
    const body=request.repeatCell;
    // The API may return presentation attributes absent from our authored rule.
    // Patch only the generated fields, preserving every other rule attribute.
    let fields=body.cell.dataValidation?body.fields.replace('dataValidation',receiptCapacityValidationMask_()):body.fields;
    const cell=JSON.parse(JSON.stringify(body.cell));
    if(cell.dataValidation)cell.dataValidation=receiptColumnValidationOwned_(cell.dataValidation);
    if(cell.userEnteredFormat?.backgroundColor) {
      cell.userEnteredFormat={backgroundColorStyle:{rgbColor:cell.userEnteredFormat.backgroundColor}};
      fields=fields.replace('userEnteredFormat.backgroundColor','userEnteredFormat.backgroundColorStyle');
    }
    return {repeatCell:{...body,cell,fields}};
  });
  const decoration=receiptCapacityDerivedBatch_(requests);
  if(decoration.length)return receiptCapacityDerivedProposal_('decoration',decoration);
  const formulas=[];let size=2;
  for(const [i,item]of plan.cases.entries()) {
    const original=shared.formulaData[i],values=original.values.map((v,row)=>v[0]!==null &&
      fresh.before.cells[row][item.column].userEnteredValue?.formulaValue!==v[0]?v:[null]);
    if(!values.some(v=>v[0]!==null))continue;
    const update={...original,values},length=Utilities.newBlob(JSON.stringify(update)).getBytes().length;
    if(length+2>1048576)throw Error('receipt_capacity_derived_batch');
    if(size+length+(formulas.length?1:0)>1048576)break;
    formulas.push(update);size+=length+(formulas.length>1?1:0);
  }
  if(formulas.length)return receiptCapacityDerivedProposal_('formulas',formulas);
  const description='KakeiboAI 確認: 固定項目・原本・計算結果の誤編集警告',rules=fresh.before.sheet_metadata.protectedRanges || [],managed=rules.filter(r=>r.description===description);
  if(managed.length>1 || managed.some(r=>r.warningOnly!==true || !Number.isInteger(r.protectedRangeId) || r.protectedRangeId<=0 ||
    receiptCanonical_(r.range)!==receiptCanonical_({sheetId:fresh.before.properties.sheetId})))throw Error('receipt_capacity_derived_warning');
  if(managed.length) {
    const mask=receiptColumnWarningMask_(fresh.before.properties.sheetId,shared.rows,plan.cases.map(i=>i.entry),archive.request_rows),rule=managed[0];
    const normalize=values=>values.map(receiptCanonical_).sort();
    if(receiptCanonical_(normalize(mask))!==receiptCanonical_(normalize(rule.unprotectedRanges || [])))return receiptCapacityDerivedProposal_('warning',[
      {updateProtectedRange:{protectedRange:{protectedRangeId:rule.protectedRangeId,unprotectedRanges:mask},fields:'unprotectedRanges'}}]);
  }
  return receiptCapacityDerivedProposal_('done',[]);
}
function receiptCapacityDerivedProposal_(kind,payload) {
  const cells=kind==='decoration'?payload.reduce((n,x)=>n+(x.repeatCell.range.endRowIndex-x.repeatCell.range.startRowIndex)*
    (x.repeatCell.range.endColumnIndex-x.repeatCell.range.startColumnIndex),0):kind==='formulas'?payload.reduce((n,x)=>n+x.values.filter(v=>v[0]!==null).length,0):0;
  return {kind,payload,cells,digest:receiptCapacitySnapshotDigest_({kind,payload,cells})};
}
function receiptCapacityRows_(plan,before,requests) {
  const rows=Array.from({length:before.properties.gridProperties.columnCount-1},()=>Array(REVIEW_COLUMN_LAYOUT.width).fill(''));
  rows.columnBindings=new Map();rows.columnCells=new Map();
  const tags=before.column_metadata.flatMap(v=>v.developerMetadata || []).filter(v=>v.metadataKey===REVIEW_COLUMN_METADATA);
  if(tags.length!==plan.cases.length || (before.sheet_metadata.developerMetadata || []).some(v=>v.metadataKey===REVIEW_COLUMN_METADATA))throw Error('receipt_capacity_case_binding');
  for(const item of plan.cases) {
    const found=tags.filter(v=>v.metadataValue===item.entry.case_id),expected={locationType:'COLUMN',dimensionRange:{sheetId:before.properties.sheetId,
      dimension:'COLUMNS',startIndex:item.column,endIndex:item.column+1}};
    if(found.length!==1 || !Number.isInteger(found[0].metadataId) || found[0].metadataId<=0 || found[0].visibility!=='DOCUMENT' ||
       receiptCanonical_(found[0].location)!==receiptCanonical_(expected))throw Error('receipt_capacity_case_binding');
    rows[item.column-1]=item.expanded;rows.columnBindings.set(item.entry.case_id,found[0].metadataId);
    for(let row=0;row<388;row++)rows.columnCells.set(row+':'+item.column,before.cells[row][item.column]);
  }
  return {rows,registered:new Set(requests.slice(1).map(r=>r[0])),formulaData:[],capacityOnly:true,decorationRequests:[]};
}
function receiptCapacityVerifyInputs_(ss,ports,plan) {
  const rows=receiptColumnVerifyControls_(ss,ports),inputs=row=>row.filter((_,i)=>![4,5,6].includes(i));
  if(rows.filter(row=>row[0]).length!==plan.cases.length || plan.cases.some(c=>
    receiptCanonical_(inputs(rows[c.column-1] || []))!==receiptCanonical_(inputs(c.expanded))))throw Error('receipt_capacity_input_changed');
  return rows;
}
function receiptCapacityVerifyCapturedInputs_(before,plan,approvedErrors=new Set()) {
  // The complete current CellData has ALREADY been read under this ScriptLock
  // and its full writable digest checked. Reuse that same fresh observation;
  // a second network reader is neither a newer ownership grant nor necessary.
  const m=REVIEW_COLUMN_LAYOUT,cells=before.cells,g=before.properties.gridProperties;
  const scalar=(cell,key)=>{
    const entered=cell.userEnteredValue || {},formula=entered.formulaValue!==undefined;
    if(formula && ![4,5,6,'item_count'].includes(key))throw Error('receipt_capacity_captured_input');
    // Google omits effectiveValue for a formula displaying an empty string.
    // Its formulaValue is not a literal input; real calculation errors below
    // remain invalid. Full source/input and final formula checks still apply.
    const value=cell.effectiveValue || (formula?{}:entered),keys=Object.keys(value);
    if(!keys.length)return '';
    if(keys.length!==1 || !['stringValue','numberValue','boolValue'].includes(keys[0]))throw Error('receipt_capacity_captured_input');
    return value[keys[0]];
  };
  if(cells.length!==g.rowCount || cells.some(row=>row.length!==g.columnCount) ||
     receiptCanonical_(before.column_metadata)!==receiptCanonical_(plan.before.column_metadata) ||
     m.fields.some(([label],row)=>scalar(cells[row][0])!==label) ||
     cells.slice(m.fields.length).some(row=>row.some(cell=>scalar(cell)!=='')))throw Error('receipt_capacity_captured_input');
  const cases=new Map(plan.cases.map(item=>[item.column,item]));
  for(let col=1;col<g.columnCount;col++) {
    const values=m.fields.map(([,key],row)=>approvedErrors.has(row+':'+col)?'':scalar(cells[row][col],key)),item=cases.get(col);
    if(!item){if(values.some(v=>v!==''))throw Error('receipt_capacity_captured_input');continue;}
    const row=receiptColumnFrom_(values,item.entry,m),inputs=v=>v.filter((_,i)=>![4,5,6].includes(i));
    if(receiptCanonical_(inputs(row))!==receiptCanonical_(inputs(item.expanded)))throw Error('receipt_capacity_captured_input');
  }
  return true;
}
function receiptCapacitySnapshotDigest_(value) {
  // Serialize the SAME typed canonical bytes directly. Materializing a second
  // object tree and recursively canonicalizing it triples large-grid memory.
  // Immutable primitive memoization is local to THIS digest. Preserve -0 bits.
  const strings=new Map(),numbers=new Map(),view=new DataView(new ArrayBuffer(8));
  const quote=value=>{
    if(strings.has(value))return strings.get(value);
    const result=receiptCanonical_(value);if(strings.size<4096)strings.set(value,result);return result;
  };
  const typed=v=>{
    if(v===null)return '["null"]';
    if(typeof v==='boolean')return '["bool","'+(v?'true':'false')+'"]';
    if(typeof v==='string')return '["string",'+quote(v)+']';
    if(typeof v==='number') {
      if(!Number.isFinite(v) || Number.isInteger(v) && !Number.isSafeInteger(v))throw Error('receipt_capacity_snapshot_number');
      const key=Object.is(v,-0)?'negative-zero':v;if(numbers.has(key))return numbers.get(key);
      view.setFloat64(0,v,false);
      const result='["number","'+Array.from({length:8},(_,i)=>view.getUint8(i).toString(16).padStart(2,'0')).join('')+'"]';
      if(numbers.size<4096)numbers.set(key,result);return result;
    }
    if(Array.isArray(v))return '["array",['+v.map(typed).join(',')+']]';
    if(!v || typeof v!=='object')throw Error('receipt_capacity_snapshot_type');
    return '["object",['+Object.keys(v).sort().map(k=>'['+quote(k)+','+typed(v[k])+']').join(',')+']]';
  };
  return receiptSheetsHash_(typed(value));
}
/** Same typed canonical bytes with bounded intermediate serialization buffers. */
function receiptCapacitySourceSnapshotDigest_(value) {
  const strings=new Map(),numbers=new Map(),view=new DataView(new ArrayBuffer(8));
  const chunks=[];let tokens=[],length=0;
  const flush=()=>{if(tokens.length){chunks.push(tokens.join(''));tokens=[];length=0;}};
  const emit=text=>{tokens.push(text);length+=text.length;if(length>=65536 || tokens.length>=2048)flush();};
  const quote=value=>{
    if(strings.has(value))return strings.get(value);
    const result=receiptCanonical_(value);if(strings.size<4096)strings.set(value,result);return result;
  };
  const write=v=>{
    if(v===null){emit('["null"]');return;}
    if(typeof v==='boolean'){emit('["bool","'+(v?'true':'false')+'"]');return;}
    if(typeof v==='string'){emit('["string",'+quote(v)+']');return;}
    if(typeof v==='number') {
      if(!Number.isFinite(v) || Number.isInteger(v) && !Number.isSafeInteger(v))throw Error('receipt_capacity_snapshot_number');
      const key=Object.is(v,-0)?'negative-zero':v;
      if(numbers.has(key)){emit(numbers.get(key));return;}
      view.setFloat64(0,v,false);
      const result='["number","'+Array.from({length:8},(_,i)=>view.getUint8(i).toString(16).padStart(2,'0')).join('')+'"]';
      if(numbers.size<4096)numbers.set(key,result);emit(result);return;
    }
    if(Array.isArray(v)) {
      emit('["array",[');
      for(let i=0;i<v.length;i++){if(i)emit(',');write(v[i]);}
      emit(']]');return;
    }
    if(!v || typeof v!=='object')throw Error('receipt_capacity_snapshot_type');
    emit('["object",[');
    const keys=Object.keys(v).sort();
    for(let i=0;i<keys.length;i++){if(i)emit(',');const key=keys[i];emit('['+quote(key)+',');write(v[key]);emit(']');}
    emit(']]');
  };
  write(value);flush();return receiptSheetsHash_(chunks.join(''));
}

function receiptCapacitySourceShape_(source) {
  const metadata={...source.sheet_metadata},compare=(a,b)=>{const x=receiptCanonical_(a),y=receiptCanonical_(b);return x<y?-1:x>y?1:0;};
  if(Object.prototype.hasOwnProperty.call(metadata,'protectedRanges'))metadata.protectedRanges=metadata.protectedRanges.map(g=>{
    const result={...g};
    result.unprotectedRanges=[...(result.unprotectedRanges || [])].sort(compare);
    return result;
  }).sort((a,b)=>a.protectedRangeId-b.protectedRangeId);
  for(const key of ['rowGroups','columnGroups'])if(Object.prototype.hasOwnProperty.call(metadata,key))
    metadata[key]=metadata[key].map(g=>({...g,collapsed:g.collapsed??false})).sort(compare);
  return {...source,sheet_metadata:metadata};
}
function receiptCapacitySourceDigest_(source) {return receiptCapacitySnapshotDigest_(receiptCapacitySourceShape_(source));}
function receiptCapacitySourceEqual_(a,b) {return receiptCanonical_(receiptCapacitySourceShape_(a))===receiptCanonical_(receiptCapacitySourceShape_(b));}
function receiptCapacityRestorePlan_(plan,current) {
  const before=plan.before,sid=before.properties.sheetId,metadata=before.sheet_metadata;
  const structure=(current.sheet_metadata.rowGroups || []).map(g=>({deleteDimensionGroup:{range:g.range}}));
  for(const [startIndex,endIndex]of [[968,1028],[388,928]])structure.push({deleteDimension:{range:{sheetId:sid,dimension:'ROWS',startIndex,endIndex}}});
  for(const group of metadata.rowGroups || [])structure.push({addDimensionGroup:{range:group.range}},{updateDimensionGroup:{dimensionGroup:group,fields:'collapsed'}});
  for(const guard of metadata.protectedRanges || [])structure.push({updateProtectedRange:{
    protectedRange:Object.fromEntries(['protectedRangeId','range','unprotectedRanges'].filter(k=>Object.prototype.hasOwnProperty.call(guard,k)).map(k=>[k,guard[k]])),fields:'range,unprotectedRanges'}});
  const cells=[];
  before.cells.forEach((values,row)=>values.forEach((original,col)=>{
    const shifted=row<388?row:row<428?row+540:row+600;
    if(receiptCanonical_(receiptColumnEntered_(original))===receiptCanonical_(receiptColumnEntered_(current.cells[shifted][col])))return;
    cells.push({repeatCell:{range:{sheetId:sid,startRowIndex:row,endRowIndex:row+1,startColumnIndex:col,endColumnIndex:col+1},
      cell:receiptColumnEntered_(original),fields:REVIEW_COLUMN_CELL_FIELDS.join(',')}});
  }));
  return {structure,cells,new_uuids:0,financial_write_count:0};
}
function receiptPDFPreparedPreservedRow_(old,entry,before) {
  const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),
    baseline=receiptColumnExpand_(purposeReviewRow_(old),old),row=receiptColumnExpand_(purposeReviewRow_(entry),entry),
    editable=new Set([7,99,100,101,103,107]);
  if(!Array.isArray(before) || before.length!==REVIEW_COLUMN_LAYOUT.width || before.some((v,i)=>
     !editable.has(i) && ![4,5,6].includes(i) && !same(v,baseline[i])))throw Error('receipt_pdf_draft_refresh_changed');
  for(const i of editable) {
    if(!purposeLiteral_(before[i]))throw Error('receipt_pdf_draft_refresh_changed');
    if(!same(before[i],baseline[i]))row[i]=before[i];
  }
  return row;
}
function receiptPDFDraftRefreshPlan_(plan) {
  const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),fail=()=>{throw Error('receipt_pdf_draft_refresh_changed');};
  if(!purposeKeys_(plan,['schema','before_entry','before_request','before_row','before_input_digest','entry','request','row',
    'registry_digest','registry_file_id','registry_payload_sha256','unit_digest','unit_snapshot_digest','capacity','posting_authority','financial_write_count','digest']))fail();
  const body={...plan};delete body.digest;
  const prepared=plan.schema==='receipt-pdf-unsigned-prepared-refresh-v1';
  if(!['receipt-pdf-held-draft-refresh-v1','receipt-pdf-unsigned-prepared-refresh-v1'].includes(plan.schema) || plan.digest!==receiptCapacitySnapshotDigest_(body) ||
     plan.capacity!==100 || plan.posting_authority!==false || plan.financial_write_count!==0)fail();
  const old=purposeReviewCase_(plan.before_entry),entry=purposeReviewCase_(plan.entry),
    a=JSON.parse(old.native_snapshot_json),b=JSON.parse(entry.native_snapshot_json);
  if(old.kind!=='pdf_accounting' || entry.kind!=='pdf_accounting' ||
     prepared!==(old.hold_reason==='native_pdf_existing_confirmation_hold') ||
     !['native_pdf_unit_item_capacity','native_pending_unknown_no_retry','native_pdf_existing_confirmation_hold'].includes(old.hold_reason) || entry.hold_reason ||
     ['schema','case_id','kind','purpose','source','original_url','display','request_id'].some(k=>!same(old[k],entry[k])) ||
     !entry.source || !['normal','unknown'].includes(entry.source.classification) ||
     entry.native_ref.namespace!=='pdf_registry' || old.native_ref.namespace!=='pdf_registry' || entry.native_ref.key!==old.native_ref.key ||
     ['page_key','page','unit_id','unit_digest'].some(k=>!same(a[k],b[k])) || b.unit_digest!==plan.unit_digest ||
     b.items_capacity!==100 || b.items_hold!=='' || !b.items_view ||
     !Array.isArray(b.items_view.item_ids) || b.items_view.item_ids.length<1 || b.items_view.item_ids.length>100 ||
     new Set(b.items_view.item_ids).size!==b.items_view.item_ids.length ||
     b.page?.automatic_classification!=='normal' || b.page.observation_complete!==true || b.page.clearly_sensitive!==false ||
     ['medical','payroll','unknown'].includes(b.page.human_page_kind) || b.page.source?.source_file_id!==entry.source.source_id ||
     b.page.source.source_content_hash!==entry.source.sha256)fail();
  if(old.hold_reason==='native_pdf_unit_item_capacity') {
    if((a.items_capacity || 40)!==40 || a.items_hold!==old.hold_reason || a.items_view!==null || b.items_view.item_ids.length<=40)fail();
  } else if(prepared) {
    if(a.items_hold!=='native_pdf_existing_confirmation_hold' || a.items_view!==null ||
       b.items_view.schema!=='native-pdf-unit-items-view-v3' ||
       !same(b.source_predecessor,Object.fromEntries(['page_key','page','unit_id','unit_digest','items_view','items_hold'].map(k=>[k,a[k]]))) ||
       ['prepared_snapshot_digest','prepared_plan_digest'].some(k=>!/^[a-f0-9]{64}$/.test(b.items_view[k] || '')))fail();
  } else if(a.items_hold!=='' || !same(a.items_view?.item_ids,b.items_view.item_ids))fail();
  for(const [e,r]of [[old,plan.before_request],[entry,plan.request]]) {
    if(!purposeKeys_(r,['schema','state','phase','kind','purpose','case_id','native_ref','entry_digest','snapshot_digest']) ||
       r.schema!=='receipt-native-review-request-v1' || r.state!=='draft' || r.phase!=='intake' || r.kind!==e.kind || r.purpose!==e.purpose ||
       r.case_id!==e.case_id || !same(r.native_ref,e.native_ref) || r.entry_digest!==receiptSheetsHash_(receiptCanonical_(e)) ||
       r.snapshot_digest!==e.baseline_digest)fail();
  }
  const inputs=row=>row.filter((_,i)=>![4,5,6].includes(i));
  if(!Array.isArray(plan.before_row) || plan.before_row.length!==REVIEW_COLUMN_LAYOUT.width ||
     (!prepared && !same(inputs(plan.before_row),inputs(receiptColumnExpand_(purposeReviewRow_(old),old)))) ||
     plan.before_input_digest!==receiptSheetsHash_(receiptCanonical_(inputs(plan.before_row))) ||
     !same(plan.row,prepared?receiptPDFPreparedPreservedRow_(old,entry,plan.before_row):receiptColumnExpand_(purposeReviewRow_(entry),entry)) ||
     !/^[A-Za-z0-9_-]{10,150}$/.test(plan.registry_file_id || '') ||
     ['registry_digest','registry_payload_sha256','unit_digest','unit_snapshot_digest'].some(k=>!/^[a-f0-9]{64}$/.test(plan[k] || '')))fail();
  return plan;
}
function receiptPDFDraftRefreshBundle_(batch) {
  if(!purposeKeys_(batch,['schema','config','selection','plans_packed','before_catalog_digest','catalog_digest','requests_digest',
       'before_source_digest','new_uuids','posting_authority','financial_write_count','digest']))throw Error('receipt_pdf_draft_refresh_changed');
  const body={...batch};delete body.digest;
  if(batch.schema!=='receipt-pdf-held-draft-refresh-batch-v1' || batch.digest!==receiptCapacitySnapshotDigest_(body) ||
     batch.new_uuids!==0 || batch.posting_authority!==false || batch.financial_write_count!==0 ||
     !Array.isArray(batch.plans_packed) || batch.plans_packed.length<1 || batch.plans_packed.length>32 ||
     ['before_catalog_digest','catalog_digest','requests_digest','before_source_digest'].some(k=>!/^[a-f0-9]{64}$/.test(batch[k] || '')))
    throw Error('receipt_pdf_draft_refresh_changed');
  const plans=batch.plans_packed.map(v=>receiptPDFDraftRefreshPlan_(receiptColumnArchiveUnpack_(v))),selected=batch.selection;
  if(new Set(plans.map(p=>p.entry.case_id)).size!==plans.length || new Set(plans.map(p=>p.entry.request_id)).size!==plans.length ||
     new Set(plans.map(p=>p.registry_file_id+':'+p.registry_payload_sha256)).size!==1 ||
     !purposeKeys_(selected,['record_digest','approval_reference','owner_quiescence_confirmed','receiver_lifecycle']) ||
     selected.record_digest!==receiptSheetsHash_(receiptCanonical_(batch.config)) || selected.owner_quiescence_confirmed!==true ||
     typeof selected.approval_reference!=='string' || !selected.approval_reference || selected.approval_reference.length>1000 ||
     !['already_off','pause_and_resume'].includes(selected.receiver_lifecycle))throw Error('receipt_pdf_draft_refresh_changed');
  return plans;
}
function receiptPDFDraftRefreshObserve_(entry,ports,c) {
  if(!receiptColumnActive_() || receiptColumnLayout_().digest!==REVIEW_COLUMN_LAYOUT.digest ||
     entry.kind!=='pdf_accounting' || !['native_pdf_unit_item_capacity','native_pending_unknown_no_retry','native_pdf_existing_confirmation_hold'].includes(entry.hold_reason))
    throw Error('receipt_pdf_draft_refresh_changed');
  const same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),catalog=receiptReviewCatalog_(ports),
    found=catalog.entries.filter(e=>e.case_id===entry.case_id || e.request_id===entry.request_id),history=receiptReviewRequests_(ports,catalog.entries);
  if(found.length!==1 || !same(found[0],entry) || history.slice(1).some(r=>r[0]===entry.request_id || r[1]===entry.case_id))
    throw Error('receipt_pdf_draft_refresh_owned');
  const sheet=SpreadsheetApp.openById(c.spreadsheet_id).getSheetByName('確認'),rows=receiptColumnRead_(c,sheet,catalog.entries),
    matches=rows.map((r,i)=>({r,i})).filter(x=>x.r[0]===entry.case_id);
  if(matches.length!==1)throw Error('receipt_pdf_draft_refresh_changed');
  const {r:row,i:index}=matches[0],expected=receiptColumnExpand_(purposeReviewRow_(entry),entry),
    inputs=r=>r.filter((_,i)=>![4,5,6].includes(i));
  let formulas=0;
  REVIEW_COLUMN_LAYOUT.fields.forEach(([,key],at)=>{
    if(![4,5,6,'item_count'].includes(key) && rows.columnCells.get(at+':'+(index+1))?.userEnteredValue?.formulaValue)formulas++;
  });
  return {entry,row,entry_digest:receiptSheetsHash_(receiptCanonical_(entry)),input_digest:receiptSheetsHash_(receiptCanonical_(inputs(row))),
    untouched:formulas===0 && same(inputs(row),inputs(expected)),formula_inputs:formulas,financial_write_count:0};
}
function receiptPDFDraftRefreshCommand_(command,c,props) {
  const fail=code=>{throw Error('receipt_pdf_draft_refresh_'+code);},same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b);
  if(!purposeKeys_(command,['action','record_digest','file_id','payload_sha256']) ||
     !['capacity_refresh_pause','capacity_refresh_apply','capacity_refresh_finish','capacity_refresh_resume'].includes(command.action) ||
     !/^[a-f0-9]{64}$/.test(command.record_digest || '') || !/^[a-f0-9]{64}$/.test(command.payload_sha256 || '') ||
     !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id || ''))fail('command');
  const action=command.action.slice(17),pause=action==='pause',resume=action==='resume',after=action==='finish' || resume,
    fence='pdf-draft-refresh:'+command.record_digest;
  if(!receiptColumnActive_() || receiptColumnLayout_().digest!==REVIEW_COLUMN_LAYOUT.digest || props.getProperty('RECEIPT_GITHUB_TOKEN')!==null ||
     (pause?!c.enabled || props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true' || props.getProperty(REVIEW_STOP):
       c.enabled || ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)) || props.getProperty(REVIEW_STOP)!==(action==='finish'?fence:null)))fail('fence');
  const get=id=>{
    const reply=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+id+'?alt=media',
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(reply.getResponseCode()!==200)fail('read_unknown');return reply.getContentText();
  };
  const text=get(command.file_id);if(text.length>RECEIPT_ROOT_MAX_TEXT_UNITS_ || receiptSheetsHash_(text)!==command.payload_sha256)fail('native');
  const root=receiptStorageDecodeRoot_(text),state=root.receipt_hosted_v1,op=root.receipt_review_column_cutover_history?.[command.record_digest],
    batch=op?.batch,plans=receiptPDFDraftRefreshBundle_(batch),config=batch.config,selected=batch.selection,
    parent=root.receipt_review_column_cutover_history?.[selected.record_digest];
  if(root.manifest?.owner_email!==c.owner_email || root.manifest.spreadsheet_id===c.spreadsheet_id ||
     state?.schema!=='receipt_hosted_v1' || state.enabled!==true || state.stopped!==false || state.financial_write_enabled!==false ||
     op.schema!==batch.schema || op.phase!=={pause:'started',apply:'started',finish:'verified',resume:'restart_started'}[action] ||
     batch.digest!==command.record_digest || !same(op.config,config) ||
     !purposeKeys_(config,['schema','source_layout','target_layout','native_file_id','spreadsheet_id','backup','source_digest','catalog_digest',
       'requests_digest','cases_digest','approval_reference','owner_quiescence_confirmed','receiver_lifecycle']) ||
     config.schema!=='receipt-review-capacity-cutover-v1' || config.native_file_id!==command.file_id || config.spreadsheet_id!==c.spreadsheet_id ||
     config.source_layout!==REVIEW_COLUMN_LAYOUT_V1.digest || config.target_layout!==REVIEW_COLUMN_LAYOUT.digest ||
     config.owner_quiescence_confirmed!==true || !parent || parent.schema!==config.schema || parent.phase!=='complete' ||
     !same(parent.config,config) || parent.readback?.verified!==true || Object.hasOwn(parent,'restoration') ||
     (pause || resume) && selected.receiver_lifecycle!=='pause_and_resume' ||
     Object.values(state.requests).some(r=>r.state==='started' || r.posting && r.posting.phase!=='complete') ||
     Object.values(state.records).some(r=>!['analyzed','review','held','validated_unposted','synthetic_complete','posted'].includes(r.state)))fail('native');
  receiptCapacityBackupReference_(config.backup,c.owner_email);
  const ss=SpreadsheetApp.openById(c.spreadsheet_id),sheet=ss.getSheetByName('確認'),ports=receiptReviewPorts_(c),
    catalog=receiptReviewCatalog_(ports),history=receiptReviewRequests_(ports,catalog.entries);
  if(ss.getOwner()?.getEmail()!==c.owner_email || ss.getEditors().some(u=>u.getEmail()!==c.owner_email) ||
     receiptCapacitySnapshotDigest_(history)!==batch.requests_digest ||
     receiptCapacitySnapshotDigest_(catalog.rows)!==(after?batch.catalog_digest:batch.before_catalog_digest))fail('history');
  for(const plan of plans) {
    const e=after?plan.entry:plan.before_entry,r=after?plan.request:plan.before_request,
      found=catalog.entries.filter(v=>v.case_id===e.case_id || v.request_id===e.request_id);
    if(found.length!==1 || !same(found[0],e) || !same(state.requests[e.request_id],r) ||
       history.slice(1).some(v=>v[0]===e.request_id || v[1]===e.case_id))fail('owned');
  }
  const current=receiptColumnGridBackup_(c,true),source={...current.source};delete source.spreadsheet_id;
  if(after) {
    if(op.readback?.verified!==true || !/^[a-f0-9]{64}$/.test(op.readback.postimage_digest || '') ||
       receiptCapacitySourceDigest_(source)!==op.readback.postimage_digest)fail('postimage');
    const rows=receiptColumnVerifyControls_(ss,ports),inputs=r=>r.filter((_,i)=>![4,5,6].includes(i));
    for(const plan of plans)if(!same(inputs(rows.find(r=>r[0]===plan.entry.case_id) || []),inputs(plan.row)))fail('input');
    if(resume) {
      receiptReviewRegistrationEnableCore_(true);receiptHostedStartCore_();
      return {record_digest:command.record_digest,receiver_resumed:true,financial_write_count:0};
    }
    props.deleteProperty(REVIEW_STOP);
    return {record_digest:command.record_digest,verified:true,financial_write_count:0};
  }
  if(receiptCapacitySourceDigest_(source)!==batch.before_source_digest)fail('preimage');
  const registryText=get(plans[0].registry_file_id);
  if(Utilities.newBlob(registryText).getBytes().length>4194304 || receiptSheetsHash_(registryText)!==plans[0].registry_payload_sha256)fail('registry');
  const registry=JSON.parse(registryText);
  if(registry.schema!=='pdf-intake-current-v1' || !registry.pages || typeof registry.pages!=='object')fail('registry');
  for(const plan of plans) {
    const prepared=plan.schema==='receipt-pdf-unsigned-prepared-refresh-v1';
    const native=JSON.parse(plan.before_entry.native_snapshot_json),record=registry.pages[native.page_key],unit=record?.units?.[native.unit_id],
      all=Object.values(registry.pages).filter(r=>r.page?.source?.source_file_id===plan.entry.source.source_id),s=native.page.source;
    if(!same(record?.page,native.page) || receiptCapacitySnapshotDigest_(unit)!==plan.unit_snapshot_digest ||
       unit.intent!==null || unit.readback!==null || unit.posting_authority!==null ||
       (!prepared && (unit.candidate?.ui_projected || unit.candidate?.posting!=null)) || unit.candidate?.confirmation_journal!=null ||
       all.length!==s.page_count || new Set(all.map(r=>r.page.page_number)).size!==s.page_count ||
       all.some(r=>!same(r.page.source,s) || r.page.page_number<1 || r.page.page_number>s.page_count ||
         r.page.automatic_classification!=='normal' || r.page.observation_complete!==true || r.page.clearly_sensitive!==false ||
         ['medical','payroll','unknown'].includes(r.page.human_page_kind) || r.status==='privacy_observation_changed'))fail('registry');
    if(prepared) {
      const saved=unit.candidate?.posting,view=JSON.parse(plan.entry.native_snapshot_json).items_view,
        ids=unit.candidate?.record?.items?.map(i=>i.item_id);
      if(!purposeKeys_(saved,['snapshot','parsed','plan_digest','unit_binding']) ||
         saved.plan_digest!==view.prepared_plan_digest || receiptCapacitySnapshotDigest_(saved.snapshot)!==view.prepared_snapshot_digest ||
         !same(saved.unit_binding,{receipt_unit_id:native.unit_id,segmentation_digest:unit.candidate.manifest.segmentation_digest,item_identities:ids}) ||
         !same(ids,view.item_ids))fail('registry');
    }
    // Refuse an oversized generated formula before pause or cell writes.
    // A capacity change must not leave a draft halfway through decoration.
    const generated=[...receiptColumnTotals_(plan.entry),receiptColumnResult_(plan.entry,
      !!ss.getSheetByName('_receipt_tax_corrections'),!!ss.getSheetByName('_receipt_policy_reviews'))];
    if(generated.some(f=>typeof f!=='string' || !f.startsWith('=') || f.length>REVIEW_COLUMN_LAYOUT.max_cell_text))fail('formula_capacity');
    const observation=receiptPDFDraftRefreshObserve_(plan.before_entry,ports,c);
    if((!prepared && !observation.untouched) || observation.formula_inputs!==0 || observation.input_digest!==plan.before_input_digest ||
       !same(observation.row.filter((_,i)=>![4,5,6].includes(i)),plan.before_row.filter((_,i)=>![4,5,6].includes(i))))fail('input');
    receiptReviewSourceAtRegistration_(plan.before_entry.source,c,plan.before_entry,true);
  }
  if(pause) {
    receiptReviewRegistrationDisableCore_();receiptReviewStopCore_();
    return {record_digest:command.record_digest,receiver_paused:true,financial_write_count:0};
  }
  const rows=receiptColumnRead_(c,sheet,catalog.entries),requests=[],shared={rows,registered:new Set(history.slice(1).map(r=>r[0])),
    formulaData:[],capacityOnly:true,decorationRequests:[],refreshCaseIds:new Set(plans.map(p=>p.entry.case_id))};
  for(const plan of plans) {
    const index=rows.findIndex(r=>r[0]===plan.entry.case_id),col=index+1,values=receiptColumnTo_(plan.row,plan.entry),
      catalogIndex=catalog.rows.findIndex((r,i)=>i>0 && r[6]===plan.entry.request_id),catalogSheet=ss.getSheetByName(REVIEW_CASE_TAB);
    if(index<0 || catalogIndex<1)fail('input');
    requests.push({updateCells:{range:{sheetId:catalogSheet.getSheetId(),startRowIndex:catalogIndex,endRowIndex:catalogIndex+1,startColumnIndex:0,endColumnIndex:7},
      rows:[{values:[...purposeSourceFields_(plan.entry),receiptCanonical_(plan.entry),receiptSheetsHash_(receiptCanonical_(plan.entry)),plan.entry.request_id]
        .map(v=>({userEnteredValue:receiptColumnLiteral_(v)}))}],fields:'userEnteredValue'}});
    REVIEW_COLUMN_LAYOUT.fields.forEach(([,key],r)=>{
      if([4,5,6].includes(key))return;
      const old=rows.columnCells.get(r+':'+col) || {},literal=receiptColumnLiteral_(values[r]);
      if(same(old.userEnteredValue || {},literal) || values[r]==='' && !old.userEnteredValue)return;
      if(old.chipRuns?.length || old.textFormatRuns?.some(run=>typeof literal.stringValue!=='string' || run.startIndex>=literal.stringValue.length))fail('rich_text');
      const cell={userEnteredValue:literal};if(old.textFormatRuns)cell.textFormatRuns=old.textFormatRuns;
      requests.push({updateCells:{range:{sheetId:sheet.getSheetId(),startRowIndex:r,endRowIndex:r+1,startColumnIndex:col,endColumnIndex:col+1},
        rows:[{values:[cell]}],fields:'userEnteredValue'+(old.textFormatRuns?',textFormatRuns':'')}});
    });
    const register=REVIEW_COLUMN_LAYOUT.fields.findIndex(f=>f[1]===8);
    if(rows.columnCells.get(register+':'+col)?.dataValidation)fail('custom_registration_control');
    rows[index]=plan.row;
  }
  props.setProperty(REVIEW_STOP,fence);
  for(const batch of receiptCapacityBatches_(requests,'requests'))receiptReviewSendRequests_(batch,c);
  for(const plan of plans)receiptColumnDecorate_(ss,0,plan.entry,ports,false,shared);
  for(const batch of receiptCapacityBatches_(shared.decorationRequests,'requests'))receiptReviewSendRequests_(batch,c);
  for(const batch of receiptCapacityBatches_(shared.formulaData,'formulas'))receiptColumnFilteredWrite_(c,batch,'USER_ENTERED');
  const checked=receiptColumnVerifyControls_(ss,ports),inputs=r=>r.filter((_,i)=>![4,5,6].includes(i));
  for(const update of shared.formulaData) {
    const caseId=plans.find(p=>checked.columnBindings.get(p.entry.case_id)===update.dataFilter.developerMetadataLookup.metadataId)?.entry.case_id,
      col=checked.findIndex(row=>row[0]===caseId)+1;
    if(col<1)fail('formulas');
    update.values.forEach((row,r)=>{
      if(row[0]!==null && (row[0].length>REVIEW_COLUMN_LAYOUT.max_cell_text ||
        checked.columnCells.get(r+':'+col)?.userEnteredValue?.formulaValue!==row[0]))fail('formulas');
    });
  }
  for(const plan of plans)if(!same(inputs(checked.find(r=>r[0]===plan.entry.case_id) || []),inputs(plan.row)))fail('input');
  if(receiptColumnUpdateWarning_(ss,ports,checked)==='unconfirmed')fail('warning_unknown');
  return {record_digest:command.record_digest,cases:plans.length,financial_write_count:0};
}
/** Owner-only GET: predict the single layout-property change, exposing no values. */
function receiptReviewCapacityFinancialStatus() {
  return receiptSheetsLocked_(()=>{
    receiptReviewConfig_();const props=PropertiesService.getScriptProperties(),m=receiptColumnLayout_();
    if(!receiptColumnActive_() || ![40,100].includes(m.max_items) || props.getProperty(REVIEW_STOP) ||
       props.getProperty('RECEIPT_GITHUB_TOKEN')!==null)throw Error('receipt_capacity_financial_pause_changed');
    const peers=props.getProperties();delete peers.RECEIPT_REVIEW_SHARED_SOURCES_JSON;
    const before=receiptSheetsHash_(receiptCanonical_(peers));
    peers[REVIEW_COLUMN_PROPERTY]=JSON.stringify({schema:REVIEW_COLUMN_LAYOUT.schema,digest:REVIEW_COLUMN_LAYOUT.digest});
    return {schema:'receipt-capacity-financial-pause-v1',capacity:m.max_items,peer_properties_sha256:before,
      target_peer_properties_sha256:receiptSheetsHash_(receiptCanonical_(peers)),financial_write_count:0};
  });
}
function receiptCapacityCommand_(command,c,props) {
  if(['capacity_plan_formula_repair','capacity_apply_formula_repair'].includes(command?.action))return receiptCapacityFormulaRepair_(command,c,props);
  if(['capacity_plan_derived_step','capacity_apply_derived_step'].includes(command?.action))return receiptCapacityDerivedStep_(command,c,props);
  if(command?.action==='capacity_complete_derived')return receiptCapacityCompleteDerived_(command,c,props);
  if(typeof command?.action==='string' && command.action.startsWith('capacity_no_effect_'))return receiptCapacityNoEffectCommand_(command,c,props);
  if(typeof command?.action==='string' && command.action.startsWith('capacity_refresh_'))return receiptPDFDraftRefreshCommand_(command,c,props);
  if(!purposeKeys_(command,['action','record_digest','file_id','payload_sha256']) ||
     !['capacity_pause','capacity_apply','capacity_finish','capacity_resume','capacity_restore_pause','capacity_restore_apply','capacity_restore_finish','capacity_restore_resume',
       'capacity_verify_no_effect','capacity_recovery_pause'].includes(command.action) ||
     !/^[a-f0-9]{64}$/.test(command.record_digest) || !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) ||
     !/^[a-f0-9]{64}$/.test(command.payload_sha256))throw Error('receipt_capacity_command_changed');
  const checking=command.action==='capacity_verify_no_effect',recovering=command.action==='capacity_recovery_pause',
    restoring=command.action.startsWith('capacity_restore_'),action=checking || recovering?'pause':command.action.slice(restoring?17:9),pause=action==='pause',resume=action==='resume',after=action==='finish' || resume,
    m=(after!==restoring)?REVIEW_COLUMN_LAYOUT:REVIEW_COLUMN_LAYOUT_V1,fence=(restoring?'capacity-restore:':'capacity:')+command.record_digest,off=[null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED));
  if(!receiptColumnActive_() || receiptColumnLayout_().digest!==m.digest || props.getProperty('RECEIPT_GITHUB_TOKEN')!==null ||
     (pause? !c.enabled || props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true' || props.getProperty(REVIEW_STOP):
      c.enabled || !off || props.getProperty(REVIEW_STOP)!==(action==='finish'?fence:null)))throw Error('receipt_capacity_fence');
  const response=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
    {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
  if(response.getResponseCode()!==200)throw Error('receipt_capacity_native_unknown');
  const text=response.getContentText();
  if(text.length>2000000 || receiptSheetsHash_(text)!==command.payload_sha256)throw Error('receipt_capacity_native_unknown');
  const root=receiptStorageDecodeRoot_(text),operation=root.receipt_review_column_cutover_history?.[command.record_digest],state=root.receipt_hosted_v1,
    config=operation?.config;
  if(root.manifest?.owner_email!==c.owner_email || operation?.schema!=='receipt-review-capacity-cutover-v1' ||
     operation.phase!==(restoring?({pause:'capacity_restore_started',apply:'capacity_restore_started',finish:'capacity_restore_verified',resume:'capacity_restore_restart_started'}):
       {pause:'started',apply:'started',finish:'verified',resume:'restart_started'})[action] ||
     !purposeKeys_(config,['schema','source_layout','target_layout','native_file_id','spreadsheet_id','backup','source_digest','catalog_digest','requests_digest',
       'cases_digest','approval_reference','owner_quiescence_confirmed','receiver_lifecycle']) || config.schema!==operation.schema ||
     receiptSheetsHash_(receiptCanonical_(config))!==command.record_digest || config.native_file_id!==command.file_id ||
     config.spreadsheet_id!==c.spreadsheet_id || config.source_layout!==REVIEW_COLUMN_LAYOUT_V1.digest || config.target_layout!==REVIEW_COLUMN_LAYOUT.digest ||
     config.owner_quiescence_confirmed!==true || typeof config.approval_reference!=='string' || !config.approval_reference || config.approval_reference.length>1000 ||
     !['already_off','pause_and_resume'].includes(config.receiver_lifecycle) || (pause || resume) && config.receiver_lifecycle!=='pause_and_resume' ||
     state?.enabled!==true || state.financial_write_enabled!==false || state.stopped!==false ||
     !state.records || Array.isArray(state.records) || !state.requests || Array.isArray(state.requests) ||
     Object.values(state.requests).some(r=>r.state==='started' || r.posting && r.posting.phase!=='complete'))throw Error('receipt_capacity_native_binding');
  const archive=receiptCapacityLoadBackup_(config.backup,c),plan=receiptCapacityArchivePlan_(archive,c.spreadsheet_id),source=archive.source;
  if(config.source_digest!==archive.record.source_digest || config.catalog_digest!==archive.record.catalog_digest ||
     config.requests_digest!==archive.record.requests_digest || config.cases_digest!==receiptCapacityCasesDigest_(plan) || operation.cases!==plan.cases.length ||
     archive.request_rows.slice(1).some(r=>['検証中','記帳照合中','結果不明・照合待ち'].includes(r[7])))throw Error('receipt_capacity_archive_binding');
  const ss=SpreadsheetApp.openById(c.spreadsheet_id),sheet=ss.getSheetByName('確認'),ports=receiptReviewPorts_(c);
  if(ss.getOwner()?.getEmail()!==c.owner_email || ss.getEditors().some(user=>user.getEmail()!==c.owner_email) ||
     sheet.getSheetId()!==source.properties.sheetId || receiptCanonical_(ports.readCases())!==receiptCanonical_(archive.catalog_rows) ||
     receiptCanonical_(ports.readRequests())!==receiptCanonical_(archive.request_rows))throw Error('receipt_capacity_history_changed');
  if(checking || recovering) {
    const base=['schema','phase','config','native_before_sha256','unrelated_before_sha256','cases'];
    if(checking ? !purposeKeys_(operation,base) : !purposeKeys_(operation,[...base,'recovery']))throw Error('receipt_capacity_recovery_changed');
    if(recovering) {
      const r=operation.recovery,a=r?.approval,b=r?.before_operation,old={...operation};delete old.recovery;
      if(!purposeKeys_(r,['schema','phase','approval','before_operation','no_effect_readback']) ||
         r.schema!=='receipt-capacity-no-effect-continuation-v1' || r.phase!=='started' ||
         !purposeKeys_(a,['schema','record_digest','operation_digest','before_native_sha256','before_root_digest','failed_run_id','approval_reference','registry_sha256','peer_sha256','unrelated_sha256']) ||
         a.schema!==r.schema || a.record_digest!==command.record_digest || !/^[1-9][0-9]{0,19}$/.test(a.failed_run_id) ||
         typeof a.approval_reference!=='string' || !a.approval_reference || a.approval_reference.length>1000 ||
         !['record_digest','operation_digest','before_native_sha256','before_root_digest','registry_sha256','peer_sha256','unrelated_sha256']
           .every(k=>typeof a[k]==='string' && /^[a-f0-9]{64}$/.test(a[k])) ||
         !purposeKeys_(b,base) || receiptCanonical_(b)!==receiptCanonical_(old) ||
         receiptSheetsHash_(receiptCanonical_(b))!==a.operation_digest || a.unrelated_sha256!==operation.unrelated_before_sha256 ||
         receiptCanonical_(r.no_effect_readback)!==receiptCanonical_({record_digest:command.record_digest,no_effect_verified:true,cases:operation.cases,financial_write_count:0}))
        throw Error('receipt_capacity_recovery_changed');
      const peers=props.getProperties();delete peers.RECEIPT_REVIEW_SHARED_SOURCES_JSON;
      if(receiptSheetsHash_(receiptCanonical_(peers))!==a.peer_sha256)throw Error('receipt_capacity_recovery_peer_changed');
    }
    // A previous exception or HTTP status alone is never a no-effect proof.
    // Compare the entire current writable tab inside this same ScriptLock.
    const fresh=receiptColumnGridBackup_(c,true),actual={...fresh.source};delete actual.spreadsheet_id;
    if(!receiptCapacitySourceEqual_(actual,source) || receiptCanonical_(ports.readCases())!==receiptCanonical_(archive.catalog_rows) ||
       receiptCanonical_(ports.readRequests())!==receiptCanonical_(archive.request_rows))throw Error('receipt_capacity_recovery_preimage_changed');
    if(checking)return {record_digest:command.record_digest,no_effect_verified:true,cases:operation.cases,financial_write_count:0};
  }
  if(restoring) {
    const restoration=operation.restoration,approval=restoration?.approval;
    if(!purposeKeys_(approval,['record_digest','approval_reference']) || approval.record_digest!==command.record_digest ||
       typeof approval.approval_reference!=='string' || !approval.approval_reference || approval.approval_reference.length>1000 ||
       !/^[a-f0-9]{64}$/.test(restoration.postimage_digest) || !/^[a-f0-9]{64}$/.test(restoration.inverse_digest) ||
       restoration.complete!==undefined || operation.readback?.verified!==true || operation.readback.postimage_digest!==restoration.postimage_digest)throw Error('receipt_capacity_restore_binding');
    const fresh=receiptColumnGridBackup_(c,true),actual={...fresh.source};delete actual.spreadsheet_id;
    if(after) {
      if(restoration.readback?.verified!==true || !receiptCapacitySourceEqual_(actual,source))throw Error('receipt_capacity_restore_readback');
      if(resume) {
        receiptReviewRegistrationEnableCore_(true);receiptHostedStartCore_();
        return {record_digest:command.record_digest,receiver_resumed:true,financial_write_count:0};
      }
      props.deleteProperty(REVIEW_STOP);return {record_digest:command.record_digest,verified:true,financial_write_count:0};
    }
    if(receiptCapacitySourceDigest_(actual)!==restoration.postimage_digest)throw Error('receipt_capacity_restore_input_changed');
    const inverse=receiptCapacityRestorePlan_(plan,fresh.before);
    if(receiptCapacitySnapshotDigest_(inverse)!==restoration.inverse_digest || Utilities.newBlob(JSON.stringify({requests:inverse.structure})).getBytes().length>2000000)
      throw Error('receipt_capacity_restore_plan_changed');
    if(pause) {
      receiptReviewRegistrationDisableCore_();receiptReviewStopCore_();
      return {record_digest:command.record_digest,receiver_paused:true,financial_write_count:0};
    }
    if(receiptCanonical_(receiptReviewConfig_())!==receiptCanonical_(c) || props.getProperty(REVIEW_STOP) ||
       ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)))throw Error('receipt_capacity_configuration_changed');
    props.setProperty(REVIEW_STOP,fence);receiptReviewSendRequests_(inverse.structure,c);
    // Keep the native and Script fences through all single-attempt sends.
    for(const batch of receiptCapacityBatches_(inverse.cells,'requests'))receiptReviewSendRequests_(batch,c);
    props.setProperty(REVIEW_COLUMN_PROPERTY,JSON.stringify({schema:REVIEW_COLUMN_LAYOUT_V1.schema,digest:REVIEW_COLUMN_LAYOUT_V1.digest}));
    const read=receiptColumnGridBackup_(c,true),restored={...read.source};delete restored.spreadsheet_id;
    if(!receiptCapacitySourceEqual_(restored,source))throw Error('receipt_capacity_restore_postimage');
    return {record_digest:command.record_digest,cases:plan.cases.length,financial_write_count:0};
  }
  if(pause) {
    receiptReviewRegistrationDisableCore_();receiptReviewStopCore_();
    return {record_digest:command.record_digest,receiver_paused:true,financial_write_count:0};
  }
  if(after) {
    if(operation.derived_steps) {
      const record=receiptCapacityDerivedRecord_(operation,command.record_digest);
      if(record.phase!=='running' || record.steps.some(s=>s.phase!=='verified') || record.readback?.verified!==true ||
         receiptCanonical_(record.readback)!==receiptCanonical_(operation.readback) || record.current_source_digest!==operation.readback.postimage_digest)
        throw Error('receipt_capacity_derived_step_readback');
    }
    if(operation.readback?.verified!==true || !/^[a-f0-9]{64}$/.test(operation.readback.postimage_digest))throw Error('receipt_capacity_readback_missing');
    const read=receiptColumnGridBackup_(c,true),actual={...read.source};delete actual.spreadsheet_id;
    if(receiptCapacitySourceDigest_(actual)!==operation.readback.postimage_digest)throw Error('receipt_capacity_postimage_changed');
    if(operation.derived_steps)receiptCapacityVerifyCapturedInputs_(read.before,plan);
    else receiptCapacityVerifyInputs_(ss,ports,plan);
    if(resume) {
      receiptReviewRegistrationEnableCore_(true);receiptHostedStartCore_();
      return {record_digest:command.record_digest,receiver_resumed:true,financial_write_count:0};
    }
    props.deleteProperty(REVIEW_STOP);
    return {record_digest:command.record_digest,verified:true,financial_write_count:0};
  }
  const fresh=receiptColumnGridBackup_(c,true),actual={...fresh.source};delete actual.spreadsheet_id;
  if(!receiptCapacitySourceEqual_(actual,source))throw Error('receipt_capacity_preimage_changed');
  const current=receiptCapacityPrepare_(fresh.before,plan.cases.map(c=>c.entry));
  if(receiptCapacityCasesDigest_(current)!==config.cases_digest)throw Error('receipt_capacity_input_changed');
  const shared=receiptCapacityRows_(current,fresh.before,archive.request_rows),newGroups=receiptColumnGroups_(sheet.getSheetId(),current.cases.map(c=>c.expanded),true,REVIEW_COLUMN_LAYOUT)
    .filter(r=>(r.addDimensionGroup?.range || r.updateDimensionGroup?.dimensionGroup?.range)?.startIndex>=389),
    initial=receiptCapacityCompactInitial_([...current.requests,...receiptCapacityStyleRequests_(sheet.getSheetId(),fresh.before.properties.gridProperties.columnCount),...newGroups]);
  if(Utilities.newBlob(JSON.stringify({requests:initial})).getBytes().length>2000000)throw Error('receipt_capacity_atomic_plan_too_large');
  if(receiptCanonical_(receiptReviewConfig_())!==receiptCanonical_(c) || props.getProperty(REVIEW_STOP) ||
     ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)))throw Error('receipt_capacity_configuration_changed');
  props.setProperty(REVIEW_STOP,fence);
  receiptReviewSendRequests_(initial,c); // One send; loss preserves native+Script fences.
  props.setProperty(REVIEW_COLUMN_PROPERTY,JSON.stringify({schema:REVIEW_COLUMN_LAYOUT.schema,digest:REVIEW_COLUMN_LAYOUT.digest}));
  for(const item of current.cases)receiptColumnDecorate_(ss,0,item.entry,ports,false,shared);
  const promoted=current.cases.some(c=>c.entry.schema==='receipt-review-b1' && c.entry.candidate_rows.length>40 && c.entry.candidate_rows.length<=100);
  for(const batch of receiptCapacityBatches_(receiptCapacityDecorationRequests_(shared.decorationRequests,promoted),'requests'))receiptReviewSendRequests_(batch,c);
  for(const batch of receiptCapacityBatches_(shared.formulaData,'formulas'))receiptColumnFilteredWrite_(c,batch,'USER_ENTERED');
  const verified=receiptCapacityVerifyInputs_(ss,ports,current);
  if(receiptColumnUpdateWarning_(ss,ports,verified)==='unconfirmed')throw Error('receipt_capacity_warning_unknown');
  return {record_digest:command.record_digest,cases:current.cases.length,financial_write_count:0};
}
/** New derived-only intent after a positively checked partial migration.
 * Never sends the old structural/value batch. The original journal survives.
 */
function receiptCapacityDerivedContext_(command,c,props,stepping=false,repair=null) {
  const fail=()=>{throw Error('receipt_capacity_derived_completion_changed');};
  if(!purposeKeys_(command,['action','record_digest','file_id','payload_sha256',...(repair?['formula_repair']:[])]) ||
     !/^[a-f0-9]{64}$/.test(command.record_digest) || !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) ||
     !/^[a-f0-9]{64}$/.test(command.payload_sha256) || !receiptColumnActive_() ||
     receiptColumnLayout_().digest!==REVIEW_COLUMN_LAYOUT.digest || c.enabled ||
     ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)) ||
     props.getProperty(REVIEW_STOP)!=='capacity:'+command.record_digest || props.getProperty('RECEIPT_GITHUB_TOKEN')!==null)fail();
  const response=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
    {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
  if(response.getResponseCode()!==200)fail();
  const text=response.getContentText();if(text.length>2000000 || receiptSheetsHash_(text)!==command.payload_sha256)fail();
  const root=receiptStorageDecodeRoot_(text),operation=root.receipt_review_column_cutover_history?.[command.record_digest],
    completion=operation?.completion,approval=completion?.approval,config=operation?.config,state=root.receipt_hosted_v1;
  if(root.manifest?.owner_email!==c.owner_email || operation?.schema!=='receipt-review-capacity-cutover-v1' || operation.phase!=='started' ||
     !purposeKeys_(operation,['schema','phase','config','native_before_sha256','unrelated_before_sha256','cases','completion',...(stepping?['derived_steps']:[])]) ||
     !purposeKeys_(completion,['schema','phase','approval','before_operation','partial_readback','readback']) ||
     completion.schema!=='receipt-capacity-derived-completion-v1' || completion.phase!=='started' ||
     !purposeKeys_(approval,['schema','record_digest','operation_digest','before_native_sha256','before_source_digest','failed_run_id','approval_reference']) ||
     approval.schema!==completion.schema || approval.record_digest!==command.record_digest ||
     !['operation_digest','before_native_sha256','before_source_digest'].every(k=>typeof approval[k]==='string' && /^[a-f0-9]{64}$/.test(approval[k])) ||
     !/^[1-9][0-9]{0,19}$/.test(approval.failed_run_id) || typeof approval.approval_reference!=='string' || !approval.approval_reference || approval.approval_reference.length>1000 ||
     receiptSheetsHash_(receiptCanonical_(config))!==command.record_digest || config.native_file_id!==command.file_id || config.spreadsheet_id!==c.spreadsheet_id ||
     !purposeKeys_(config,['schema','source_layout','target_layout','native_file_id','spreadsheet_id','backup','source_digest','catalog_digest','requests_digest',
       'cases_digest','approval_reference','owner_quiescence_confirmed','receiver_lifecycle']) || config.schema!==operation.schema ||
     config.source_layout!==REVIEW_COLUMN_LAYOUT_V1.digest || config.target_layout!==REVIEW_COLUMN_LAYOUT.digest ||
     config.owner_quiescence_confirmed!==true || config.receiver_lifecycle!=='pause_and_resume' ||
     state?.enabled!==true || state.financial_write_enabled!==false || state.stopped!==false ||
     !state.records || Array.isArray(state.records) || !state.requests || Array.isArray(state.requests) ||
     Object.values(state.requests).some(r=>r.state==='started' || r.posting && r.posting.phase!=='complete'))fail();
  const original={...operation};delete original.completion;delete original.derived_steps;
  if(receiptCanonical_(original)!==receiptCanonical_(completion.before_operation) ||
     receiptSheetsHash_(receiptCanonical_(original))!==approval.operation_digest ||
     receiptCanonical_(completion.readback)!=='{}' || completion.partial_readback?.inputs_verified!==true ||
     completion.partial_readback.schema!==completion.schema || completion.partial_readback.partial_source_digest!==approval.before_source_digest)fail();
  const steps=stepping?receiptCapacityDerivedRecord_(operation,command.record_digest):null;
  const archive=receiptCapacityLoadBackup_(config.backup,c),plan=receiptCapacityArchivePlan_(archive,c.spreadsheet_id);
  if(config.source_digest!==archive.record.source_digest || config.catalog_digest!==archive.record.catalog_digest ||
     config.requests_digest!==archive.record.requests_digest || config.cases_digest!==receiptCapacityCasesDigest_(plan) || operation.cases!==plan.cases.length ||
     completion.partial_readback.cases!==plan.cases.length || completion.partial_readback.catalog_digest!==config.catalog_digest ||
     completion.partial_readback.requests_digest!==config.requests_digest || completion.partial_readback.new_uuids!==0 || completion.partial_readback.financial_write_count!==0)fail();
  const ss=SpreadsheetApp.openById(c.spreadsheet_id),ports=receiptReviewPorts_(c);
  if(ss.getOwner()?.getEmail()!==c.owner_email || ss.getEditors().some(user=>user.getEmail()!==c.owner_email) ||
     receiptCanonical_(ports.readCases())!==receiptCanonical_(archive.catalog_rows) || receiptCanonical_(ports.readRequests())!==receiptCanonical_(archive.request_rows))fail();
  receiptHostedTrace_('column_cutover','derived_grid_start');
  const fresh=receiptColumnGridBackup_(c,true,stepping,repair?.check),source={...fresh.source};delete source.spreadsheet_id;
  receiptHostedTrace_('column_cutover','derived_grid_read');
  const sourceDigest=stepping?receiptCapacitySourceSnapshotDigest_(receiptCapacitySourceShape_(source)):receiptCapacitySourceDigest_(source);
  if(sourceDigest!==(steps?steps.current_source_digest:approval.before_source_digest) || fresh.before.properties.sheetId!==archive.source.properties.sheetId ||
     fresh.before.properties.gridProperties.rowCount!==archive.source.properties.gridProperties.rowCount+600 ||
     fresh.before.properties.gridProperties.columnCount!==archive.source.properties.gridProperties.columnCount)fail();
  receiptHostedTrace_('column_cutover','derived_source_verified');
  if(stepping)receiptCapacityVerifyCapturedInputs_(fresh.before,plan,repair?.verify());
  else {
    const rows=receiptColumnRead_(c,ss.getSheetByName('確認'),plan.cases.map(item=>item.entry)),inputs=row=>row.filter((_,i)=>![4,5,6].includes(i));
    if(rows.filter(row=>row[0]).length!==plan.cases.length || plan.cases.some(item=>
       receiptCanonical_(inputs(rows[item.column-1] || []))!==receiptCanonical_(inputs(item.expanded))))fail();
  }
  return {root,operation,steps,archive,plan,ss,ports,fresh};
}
function receiptCapacityCompleteDerived_(command,c,props) {
  const {archive,plan,ss,ports}=receiptCapacityDerivedContext_(command,c,props),shared=receiptCapacityRows_(plan,plan.before,archive.request_rows);
  for(const item of plan.cases)receiptColumnDecorate_(ss,0,item.entry,ports,false,shared);
  const promoted=plan.cases.some(item=>item.entry.schema==='receipt-review-b1' && item.entry.candidate_rows.length>40 && item.entry.candidate_rows.length<=100);
  if(receiptCanonical_(receiptReviewConfig_())!==receiptCanonical_(c) || props.getProperty(REVIEW_STOP)!=='capacity:'+command.record_digest ||
     ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)))fail();
  for(const batch of receiptCapacityBatches_(receiptCapacityDecorationRequests_(shared.decorationRequests,promoted),'requests'))receiptReviewSendRequests_(batch,c);
  for(const batch of receiptCapacityBatches_(shared.formulaData,'formulas'))receiptColumnFilteredWrite_(c,batch,'USER_ENTERED');
  const verified=receiptCapacityVerifyInputs_(ss,ports,plan);
  if(receiptColumnUpdateWarning_(ss,ports,verified)==='unconfirmed')throw Error('receipt_capacity_warning_unknown');
  return {record_digest:command.record_digest,cases:plan.cases.length,financial_write_count:0};
}
function receiptCapacityDerivedRecord_(operation,key) {
  const fail=()=>{throw Error('receipt_capacity_derived_step_binding');},record=operation.derived_steps,a=record?.approval,
    before={...operation};delete before.derived_steps;delete before.readback;before.phase='started';
  const fields=['schema','phase','approval','before_operation','current_source_digest','steps','readback','resumptions'];
  if(!(purposeKeys_(record,fields) || purposeKeys_(record,[...fields,'values'])) ||
     record.schema!=='receipt-capacity-derived-steps-v1' || !['running','complete'].includes(record.phase) ||
     !purposeKeys_(a,['schema','record_digest','operation_digest','before_native_sha256','before_source_digest','failed_run_id','approval_reference']) ||
     a.schema!==record.schema || a.record_digest!==key || !/^[1-9][0-9]{0,19}$/.test(a.failed_run_id) ||
     typeof a.approval_reference!=='string' || !a.approval_reference || a.approval_reference.length>1000 ||
     !['operation_digest','before_native_sha256','before_source_digest'].every(k=>typeof a[k]==='string' && /^[a-f0-9]{64}$/.test(a[k])) ||
     receiptCanonical_(record.before_operation)!==receiptCanonical_(before) || receiptSheetsHash_(receiptCanonical_(before))!==a.operation_digest ||
     !Array.isArray(record.steps) || record.steps.length>64 || !Array.isArray(record.resumptions) || record.resumptions.length>64)fail();
  const values=Object.hasOwn(record,'values')?record.values:{},used=new Set();
  // Decode and authenticate each immutable packed value once per RPC. Each
  // reconstructed history prefix still has to match its own approved digest.
  const decoded=record.steps.map(step=>{
    const proposal=receiptCapacityDerivedUnpack_(step?.proposal,null,true);
    const preimage=receiptCapacityDerivedUnpack_(step?.preimage,null,true);
    const references=new Set([...receiptCapacityDerivedReferences_(proposal),...receiptCapacityDerivedReferences_(preimage)]);
    for(const key of references)used.add(key);
    return {proposal,preimage,references};
  });
  if(!values || typeof values!=='object' || Array.isArray(values) || receiptCanonical_(Object.keys(values).sort())!==receiptCanonical_([...used].sort()))fail();
  const cache=new Map();for(const key of used)receiptCapacityDerivedValue_(values,key,cache);
  let current=a.before_source_digest;
  record.steps.forEach((step,index)=>{
    const p=receiptCapacityDerivedExpand_(decoded[index].proposal,values,cache);
    const inverse=receiptCapacityDerivedExpand_(decoded[index].preimage,values,cache);
    if(!receiptCapacityDerivedPreimage_(inverse) ||
       !purposeKeys_(step,['phase','before_source_digest','proposal','after_source_digest','preimage']) || step.before_source_digest!==current ||
       !['started','verified'].includes(step.phase) || step.phase==='started' && (record.phase!=='running' || index!==record.steps.length-1) ||
       !purposeKeys_(p,['kind','payload','cells','digest']) || !['decoration','formulas','warning'].includes(p.kind) ||
       !Array.isArray(p.payload) || !Number.isInteger(p.cells) || p.cells<0 || p.cells>4096 ||
       receiptCapacitySnapshotDigest_({kind:p.kind,payload:p.payload,cells:p.cells})!==p.digest)fail();
    if(step.phase==='verified') {
      if(typeof step.after_source_digest!=='string' || !/^[a-f0-9]{64}$/.test(step.after_source_digest))fail();current=step.after_source_digest;
    } else if(step.after_source_digest!=='')fail();
  });
  if(current!==record.current_source_digest)fail();
  for(const [index,proof]of record.resumptions.entries()) {
    const a=proof?.approval;
    if(!purposeKeys_(proof,['approval','effect','step','after_source_digest','phase']) || !['no_effect','delivered','read_only'].includes(proof.effect) ||
       !['started','verified','restart_started'].includes(proof.phase) ||
       !Number.isInteger(proof.step) || proof.step<0 || proof.step>record.steps.length ||
       !purposeKeys_(a,['schema','record_digest','operation_digest','before_native_sha256','before_source_digest','failed_run_id','approval_reference']) ||
       a.schema!=='receipt-capacity-derived-steps-reconcile-v1' || a.record_digest!==key || !/^[1-9][0-9]{0,19}$/.test(a.failed_run_id) ||
       typeof a.approval_reference!=='string' || !a.approval_reference || a.approval_reference.length>1000 ||
       !['operation_digest','before_native_sha256','before_source_digest'].every(k=>typeof a[k]==='string' && /^[a-f0-9]{64}$/.test(a[k])) ||
       a.before_source_digest!==proof.after_source_digest || proof.effect!=='read_only' &&
       (proof.step===0 || record.steps[proof.step-1].phase!=='verified' || record.steps[proof.step-1].after_source_digest!==proof.after_source_digest))fail();
    const prior={...record,phase:'running',steps:record.steps.slice(0,proof.step),resumptions:record.resumptions.slice(0,index)};
    const checkpoint={...operation,phase:proof.phase,derived_steps:prior};
    if(Object.hasOwn(prior,'values')) {
      const keep=new Set();for(let i=0;i<proof.step;i++)for(const ref of decoded[i].references)keep.add(ref);
      prior.values=Object.fromEntries([...keep].sort().map(key=>[key,values[key]]));
    }
    if(proof.effect!=='read_only')prior.steps[prior.steps.length-1]={...prior.steps.at(-1),phase:'started',after_source_digest:''};
    const last=prior.steps.at(-1);prior.current_source_digest=last?(last.phase==='verified'?last.after_source_digest:last.before_source_digest):record.approval.before_source_digest;
    if(proof.phase==='started'){delete checkpoint.readback;prior.readback={};}
    if(receiptSheetsHash_(receiptCanonical_(checkpoint))!==a.operation_digest)fail();
  }
  return record;
}
function receiptCapacityDerivedStep_(command,c,props) {
  const apply=command.action==='capacity_apply_derived_step',context=receiptCapacityDerivedContext_(command,c,props,true),record=context.steps,last=record.steps.at(-1);
  if(record.phase!=='running' || (apply?last?.phase!=='started':last && last.phase!=='verified'))throw Error('receipt_capacity_derived_step_unknown_no_retry');
  receiptHostedTrace_('column_cutover','derived_plan_start');
  const proposal=receiptCapacityDerivedNext_(context.plan,context.fresh,context.archive,context.ss,context.ports);
  receiptHostedTrace_('column_cutover','derived_plan_returned');
  if(!apply)return proposal;
  if(receiptCanonical_(proposal)!==receiptCanonical_(receiptCapacityDerivedUnpack_(last.proposal,record.values || {})) || proposal.kind==='done' ||
     receiptCanonical_(receiptReviewConfig_())!==receiptCanonical_(c) || props.getProperty(REVIEW_STOP)!=='capacity:'+command.record_digest ||
     ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)))throw Error('receipt_capacity_derived_step_changed');
  receiptHostedTrace_('column_cutover','derived_step_send');
  if(proposal.kind==='formulas')receiptColumnFilteredWrite_(c,proposal.payload,'USER_ENTERED');
  else receiptReviewSendRequests_(proposal.payload,c);
  receiptHostedTrace_('column_cutover','derived_step_returned');
  return {record_digest:command.record_digest,delta_digest:proposal.digest,financial_write_count:0};
}

/** Repair only the approved error observations in one previously verified formula step. */
function receiptCapacityFormulaRepair_(command,c,props) {
  const fail=()=>{throw Error('receipt_capacity_formula_repair_changed');};
  const scope=command.formula_repair,apply=command.action==='capacity_apply_formula_repair';
  if(!purposeKeys_(scope,['pin_digest','delta_digest','after_digest','results_digest']) ||
     Object.values(scope).some(value=>typeof value!=='string' || !/^[a-f0-9]{64}$/.test(value)))fail();
  const pin=[],coordinates=new Set(),key=(row,col)=>row+':'+col;
  const repair={
    check(cell,row,col) {
      const effective=cell.effectiveValue;
      if(!effective?.errorValue){receiptColumnEffectiveValue_(cell);return;}
      const previous=cell.userEnteredValue?.formulaValue;
      if(col<1 || ![4,5].includes(REVIEW_COLUMN_LAYOUT.fields[row]?.[1]) ||
         !purposeKeys_(cell.userEnteredValue,['formulaValue']) || typeof previous!=='string' ||
         !purposeKeys_(effective,['errorValue']) || !purposeKeys_(effective.errorValue,['type','message']) ||
         effective.errorValue.type!=='REF' || typeof effective.errorValue.message!=='string' ||
         !/循環|circular/i.test(effective.errorValue.message))fail();
      pin.push({row,col,previous,error:effective});coordinates.add(key(row,col));
      if(pin.length>28)fail();
    },
    verify() {
      if(pin.length!==28 || coordinates.size!==28 || receiptCapacitySnapshotDigest_(pin)!==scope.pin_digest)fail();
      return coordinates;
    }
  };
  const context=receiptCapacityDerivedContext_(command,c,props,true,repair),record=context.steps;
  const history=record.steps,last=history.at(-1),previous=history.at(apply?-2:-1);
  if(record.phase!=='running' || previous?.phase!=='verified' || (apply && last?.phase!=='started'))fail();
  const prior=receiptCapacityDerivedUnpack_(previous.proposal,record.values || {});
  if(prior.kind!=='formulas')fail();
  const {plan,archive,ss,ports}=context,shared=receiptCapacityRows_(plan,plan.before,archive.request_rows);
  const approved=new Map(prior.payload.map(item=>[item.dataFilter.developerMetadataLookup.metadataId,item.values]));
  const bindingByColumn=new Map(plan.cases.map(item=>[item.column,shared.rows.columnBindings.get(item.entry.case_id)]));
  if(pin.some(({row,col,previous})=>approved.get(bindingByColumn.get(col))?.[row]?.[0]!==previous))fail();
  for(const item of plan.cases)receiptColumnDecorate_(ss,0,item.entry,ports,false,shared);
  const payload=shared.formulaData.flatMap((item,i)=>{
    const col=plan.cases[i].column,values=item.values.map((value,row)=>coordinates.has(key(row,col))?value:[null]);
    return values.some(value=>value[0]!==null)?[{...item,values}]:[];
  });
  const proposal=receiptCapacityDerivedProposal_('formulas',payload);
  if(proposal.cells!==28 || proposal.digest!==scope.delta_digest)fail();
  if(!apply)return proposal;
  const proof=record.resumptions.at(-1),prefix='STOPPED_CAPACITY_OBSERVATION:';
  const reference=proof?.approval?.approval_reference || '';
  if(!reference.startsWith(prefix) || proof.step!==history.length-1 || proof.effect!=='read_only' ||
     JSON.parse(reference.slice(prefix.length)).formula_repair_digest!==receiptCapacitySnapshotDigest_(scope) ||
     receiptCanonical_(proposal)!==receiptCanonical_(receiptCapacityDerivedUnpack_(last.proposal,record.values || {})) ||
     receiptCanonical_(receiptReviewConfig_())!==receiptCanonical_(c) ||
     props.getProperty(REVIEW_STOP)!=='capacity:'+command.record_digest ||
     ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)))fail();
  receiptColumnFilteredWrite_(c,proposal.payload,'USER_ENTERED');
  return {record_digest:command.record_digest,delta_digest:proposal.digest,financial_write_count:0};
}

function receiptCapacityDerivedUnpack_(packed,values=null,raw=false) {
  const fail=()=>{throw Error('receipt_capacity_derived_proposal_changed');};
  if(!(purposeKeys_(packed,['schema','length','sha256','archives']) || purposeKeys_(packed,['schema','length','sha256','typed_sha256','archives'])) || packed.schema!=='receipt-capacity-derived-proposal-v1' ||
     !Number.isInteger(packed.length) || packed.length<=0 || packed.length>4000000 ||
     typeof packed.sha256!=='string' || !/^[a-f0-9]{64}$/.test(packed.sha256) ||
     !Array.isArray(packed.archives) || !packed.archives.length || packed.archives.length>20)fail();
  const text=packed.archives.map(archive=>{
    const value=receiptColumnArchiveUnpack_(archive);
    if(!purposeKeys_(value,['derived_fragment']) || typeof value.derived_fragment!=='string' || !value.derived_fragment.length ||
       value.derived_fragment.length>200000 || /[^\x00-\x7f]/.test(value.derived_fragment))fail();
    return value.derived_fragment;
  }).join('');
  if(text.length!==packed.length || receiptSheetsHash_(text)!==packed.sha256)fail();
  const value=JSON.parse(text);
  if(packed.typed_sha256!==undefined?receiptCapacitySnapshotDigest_(value)!==packed.typed_sha256:receiptCanonical_(value)!==text)fail();
  return values && !raw?receiptCapacityDerivedExpand_(value,values):value;
}
function receiptCapacityDerivedValue_(values,key,cache=new Map()) {
  if(!values || Array.isArray(values) || typeof key!=='string' || !/^[a-f0-9]{64}$/.test(key) || !Object.hasOwn(values,key))throw Error('receipt_capacity_derived_value');
  if(cache.has(key))return cache.get(key);
  const packet=receiptCapacityDerivedUnpack_(values[key],null,true),value=packet?.derived_value;
  if(!purposeKeys_(packet,['derived_value']) || !(typeof value==='string' && value.length>1000 ||
     value && typeof value==='object' && !Array.isArray(value) && Object.hasOwn(value,'condition')) ||
     receiptCapacitySnapshotDigest_(value)!==key)throw Error('receipt_capacity_derived_value');
  cache.set(key,value);return value;
}
function receiptCapacityDerivedExpand_(value,values,cache=new Map()) {
  const visit=v=>{
    if(purposeKeys_(v,['derived_value_sha256']))return receiptCapacityDerivedValue_(values,v.derived_value_sha256,cache);
    if(Array.isArray(v))return v.map(visit);
    if(v && typeof v==='object')return Object.fromEntries(Object.entries(v).map(([key,item])=>[key,visit(item)]));
    return v;
  };
  return visit(value);
}
function receiptCapacityDerivedReferences_(value) {
  const keys=new Set(),visit=v=>{
    if(purposeKeys_(v,['derived_value_sha256'])) {
      if(typeof v.derived_value_sha256!=='string' || !/^[a-f0-9]{64}$/.test(v.derived_value_sha256))throw Error('receipt_capacity_derived_value');
      keys.add(v.derived_value_sha256);
    } else if(Array.isArray(v))v.forEach(visit);
    else if(v && typeof v==='object')Object.values(v).forEach(visit);
  };visit(value);return keys;
}
function receiptCapacityDerivedPreimage_(value) {
  if(!Array.isArray(value?.templates))return false;
  if(value.schema==='receipt-capacity-derived-preimage-v1')return purposeKeys_(value,['schema','templates','cells','warning']) && Array.isArray(value.cells) && value.cells.length<=4096;
  if(value.schema!=='receipt-capacity-derived-preimage-v2' || !purposeKeys_(value,['schema','templates','ranges','cells_count','warning']) ||
     !Array.isArray(value.ranges) || value.ranges.length>4096 || !Number.isInteger(value.cells_count) || value.cells_count<0 || value.cells_count>4096)return false;
  let count=0;const seen=new Set();
  for(const r of value.ranges) {
    if(!Array.isArray(r) || r.length!==5 || !r.every(Number.isInteger) || r[0]<0 || r[0]>=r[1] || r[1]>2000 ||
       r[2]<1 || r[2]>=r[3] || r[3]>512 || r[4]<0 || r[4]>=value.templates.length)return false;
    count+=(r[1]-r[0])*(r[3]-r[2]);if(count>4096)return false;
    for(let row=r[0];row<r[1];row++)for(let col=r[2];col<r[3];col++) {
      const key=row+':'+col;if(seen.has(key))return false;seen.add(key);
    }
  }
  return count===value.cells_count;
}
/** Positive no-effect closure only; never sends an old migration batch. */
function receiptCapacityNoEffectCommand_(command,c,props) {
  const finish=command?.action==='capacity_no_effect_finish',checking=command?.action==='capacity_no_effect_verify',same=(a,b)=>receiptCanonical_(a)===receiptCanonical_(b),
    fail=()=>{throw Error('receipt_capacity_no_effect_changed');};
  if(!purposeKeys_(command,['action','record_digest','file_id','payload_sha256']) ||
     !['capacity_no_effect_finish','capacity_no_effect_resume','capacity_no_effect_verify'].includes(command.action) ||
     !/^[a-f0-9]{64}$/.test(command.record_digest) || !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) ||
     !/^[a-f0-9]{64}$/.test(command.payload_sha256) || !receiptColumnActive_() ||
     receiptColumnLayout_().digest!==REVIEW_COLUMN_LAYOUT_V1.digest || c.enabled ||
     ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)) ||
     props.getProperty(REVIEW_STOP)!==(finish || checking?'capacity:'+command.record_digest:null) ||
     props.getProperty('RECEIPT_GITHUB_TOKEN')!==null)fail();
  const reply=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
    {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
  if(reply.getResponseCode()!==200)fail();const text=reply.getContentText();
  if(text.length>2000000 || receiptSheetsHash_(text)!==command.payload_sha256)fail();
  const root=receiptStorageDecodeRoot_(text),operation=root.receipt_review_column_cutover_history?.[command.record_digest],
    record=root.receipt_capacity_no_effect_history?.[command.record_digest],config=operation?.config,
    approval=record?.approval,recovery=operation?.recovery,base={...operation},state=root.receipt_hosted_v1,
    unrelated={...record?.unrelated_before},
    paused=Object.entries(root.receipt_capacity_financial_pause_history || {}).filter(([,v])=>same(v.record?.capacity_configuration,config))
      .map(([key,v])=>({...v,record_digest:key}));
  delete unrelated.registry_sha256;
  delete base.recovery;
  if(root.manifest?.owner_email!==c.owner_email ||
     !(purposeKeys_(operation,['schema','phase','config','native_before_sha256','unrelated_before_sha256','cases']) ||
       purposeKeys_(operation,['schema','phase','config','native_before_sha256','unrelated_before_sha256','cases','recovery'])) ||
     operation.schema!=='receipt-review-capacity-cutover-v1' || operation.phase!=='started' ||
     !Number.isInteger(operation.cases) || operation.cases<1 ||
     !purposeKeys_(config,['schema','source_layout','target_layout','native_file_id','spreadsheet_id','backup','source_digest',
       'catalog_digest','requests_digest','cases_digest','approval_reference','owner_quiescence_confirmed','receiver_lifecycle']) ||
     config.schema!==operation.schema || receiptSheetsHash_(receiptCanonical_(config))!==command.record_digest ||
     config.native_file_id!==command.file_id || config.spreadsheet_id!==c.spreadsheet_id ||
     config.source_layout!==REVIEW_COLUMN_LAYOUT_V1.digest || config.target_layout!==REVIEW_COLUMN_LAYOUT.digest ||
     config.owner_quiescence_confirmed!==true || config.receiver_lifecycle!=='pause_and_resume' ||
     paused.length!==1 || paused[0].schema!=='receipt-capacity-financial-pause-v1' || paused[0].phase!=='paused' ||
     paused[0].record?.schema!==paused[0].schema || paused[0].record?.financial_write_enabled!==false ||
     paused[0].record?.native_file_id!==command.file_id ||
     paused[0].record_digest!==receiptSheetsHash_(receiptCanonical_(paused[0].record)) ||
     (recovery!==undefined && (!purposeKeys_(recovery,['schema','phase','approval','before_operation','no_effect_readback']) ||
     recovery.schema!=='receipt-capacity-no-effect-continuation-v1' || recovery.phase!=='started' ||
     !same(recovery.before_operation,base) ||
     !purposeKeys_(recovery.approval,['schema','record_digest','operation_digest','before_native_sha256','before_root_digest','failed_run_id',
       'approval_reference','registry_sha256','peer_sha256','unrelated_sha256']) ||
     recovery.approval.schema!==recovery.schema ||
     recovery.approval.registry_sha256!==paused[0].record.observations?.registry_sha256 ||
     recovery.approval.peer_sha256!==paused[0].record.observations?.peer_sha256 ||
     recovery.approval?.operation_digest!==receiptSheetsHash_(receiptCanonical_(base)) ||
     recovery.approval?.record_digest!==command.record_digest ||
     !same(recovery.no_effect_readback,{record_digest:command.record_digest,no_effect_verified:true,cases:operation.cases,financial_write_count:0}))) ||
     (!checking && (!purposeKeys_(record,['schema','phase','approval','operation_digest','preimage_readback','unrelated_before','unrelated_sha256','receiver_readback']) ||
     record.schema!=='receipt-capacity-no-effect-v1' || record.phase!==(finish?'started':'verified') ||
     !purposeKeys_(approval,['schema','record_digest','operation_digest','before_native_sha256','failed_run_id','approval_reference']) ||
     approval.schema!==record.schema || approval.record_digest!==command.record_digest ||
     typeof approval.approval_reference!=='string' || !approval.approval_reference || approval.approval_reference.length>1000 ||
     !/^[1-9][0-9]{0,19}$/.test(approval.failed_run_id) || !/^[a-f0-9]{64}$/.test(approval.before_native_sha256) ||
     approval.operation_digest!==record.operation_digest || record.operation_digest!==receiptSheetsHash_(receiptCanonical_(operation)) ||
     record.unrelated_before?.registry_sha256!==paused[0].record?.observations?.registry_sha256 ||
     receiptSheetsHash_(receiptCanonical_(unrelated))!==operation.unrelated_before_sha256 ||
     receiptSheetsHash_(receiptCanonical_(record.unrelated_before))!==record.unrelated_sha256 ||
     !same(record.receiver_readback,{}) ||
     !same(record.preimage_readback,{verified:true,source_digest:config.source_digest,cases:operation.cases,new_uuids:0,financial_write_count:0}))) ||
     state?.enabled!==true || state.financial_write_enabled!==false || state.stopped!==false || state.review_only_plan ||
     !state.records || Array.isArray(state.records) || !state.requests || Array.isArray(state.requests) ||
     Object.values(state.requests).some(r=>r.state==='started' || r.posting && r.posting.phase!=='complete'))fail();
  const archive=receiptCapacityLoadBackup_(config.backup,c),plan=receiptCapacityArchivePlan_(archive,c.spreadsheet_id),
    ss=SpreadsheetApp.openById(c.spreadsheet_id),ports=receiptReviewPorts_(c);
  if(ss.getOwner()?.getEmail()!==c.owner_email || ss.getEditors().some(user=>user.getEmail()!==c.owner_email) ||
     config.source_digest!==archive.record.source_digest || config.catalog_digest!==archive.record.catalog_digest ||
     config.requests_digest!==archive.record.requests_digest || config.cases_digest!==receiptCapacityCasesDigest_(plan) ||
     operation.cases!==plan.cases.length || !same(ports.readCases(),archive.catalog_rows) || !same(ports.readRequests(),archive.request_rows))fail();
  const fresh=receiptColumnGridBackup_(c,true),source={...fresh.source};delete source.spreadsheet_id;
  if(!receiptCapacitySourceEqual_(source,archive.source) || !same(ports.readCases(),archive.catalog_rows) ||
     !same(ports.readRequests(),archive.request_rows) || !same(receiptReviewConfig_(),c))fail();
  if(checking)return {record_digest:command.record_digest,no_effect_verified:true,cases:operation.cases,financial_write_count:0};
  if(finish) {
    props.deleteProperty(REVIEW_STOP);
    return {record_digest:command.record_digest,no_effect_verified:true,financial_write_count:0};
  }
  receiptReviewRegistrationEnableCore_(true);receiptHostedStartCore_();
  return {record_digest:command.record_digest,receiver_resumed:true,financial_write_count:0};
}
function receiptColumnArchiveUnpack_(packed) {
  if(!purposeKeys_(packed,['schema','bytes','sha256','data_b64']) || packed.schema!=='receipt-column-ui-archive-gzip-v1' ||
     !Number.isSafeInteger(packed.bytes) || packed.bytes<=0 || packed.bytes>600000 || !/^[a-f0-9]{64}$/.test(packed.sha256) ||
     typeof packed.data_b64!=='string' || packed.data_b64.length>266668 || !/^[A-Za-z0-9+/]*={0,2}$/.test(packed.data_b64))throw Error('column_cutover_archive_encoding');
  const bytes=Utilities.base64Decode(packed.data_b64),n=bytes.length;
  if(n<18 || n>200000 || (bytes[0]&255)!==31 || (bytes[1]&255)!==139 || (bytes[2]&255)!==8 || bytes[3]!==0 ||
     (((bytes[n-4]&255)+((bytes[n-3]&255)<<8)+((bytes[n-2]&255)<<16)+((bytes[n-1]&255)<<24))>>>0)!==packed.bytes)
    throw Error('column_cutover_archive_encoding');
  const blob=Utilities.ungzip(Utilities.newBlob(bytes,'application/gzip')),text=blob.getDataAsString('UTF-8');
  if(blob.getBytes().length!==packed.bytes || receiptSheetsHash_(text)!==packed.sha256)throw Error('column_cutover_archive_encoding');
  return JSON.parse(text);
}
function receiptColumnEntered_(cell) {
  return Object.fromEntries(REVIEW_COLUMN_CELL_FIELDS.filter(k=>Object.prototype.hasOwnProperty.call(cell,k)).map(k=>[k,cell[k]]));
}
function receiptColumnEffectiveValue_(cell) {
  const value=cell.effectiveValue || {},keys=Object.keys(value);
  if(!keys.length)return '';
  if(keys.length!==1 || !['stringValue','numberValue','boolValue'].includes(keys[0]))throw Error('column_cutover_cell_error');
  return value[keys[0]];
}
function receiptColumnCellRuns_(cells,sheetId,validateEffective=false,check=receiptColumnEffectiveValue_) {
  const out=[],mask=REVIEW_COLUMN_CELL_FIELDS.join(','),signatures=new Map();
  const canonical=cell=>{
    // Key by immutable complete JSON, never object identity or a stale sheet.
    // Equal keys necessarily have equal old canonical signatures. Different
    // property order only misses this optimization; no comparison is omitted.
    const key=JSON.stringify(cell);if(signatures.has(key))return signatures.get(key);
    const value=receiptCanonical_(cell);if(signatures.size<4096)signatures.set(key,value);return value;
  };
  for(let col=0;col<cells[0].length;col++) {
    if(validateEffective)check(cells[0][col],0,col);
    let start=0,prior=receiptColumnEntered_(cells[0][col]),priorKey=canonical(prior);
    for(let row=1;row<=cells.length;row++) {
      if(validateEffective && row<cells.length)check(cells[row][col],row,col);
      const current=row<cells.length?receiptColumnEntered_(cells[row][col]):null;
      const currentKey=canonical(current);
      if(currentKey!==priorKey) {
        out.push({repeatCell:{range:{sheetId,startRowIndex:start,endRowIndex:row,startColumnIndex:col,endColumnIndex:col+1},cell:prior,fields:mask}});
        start=row;prior=current;priorKey=currentKey;
      }
    }
  }
  return out;
}
function receiptColumnLegacyBackup_(c) {
  return receiptColumnGridBackup_(c,false);
}
function receiptColumnGridBackup_(c,capacity,adaptive=false,check) {
  const sheet=SpreadsheetApp.openById(c.spreadsheet_id).getSheetByName('確認');
  const fields='spreadsheetId,sheets(properties,protectedRanges,merges,charts,slicers,tables,conditionalFormats,bandedRanges,basicFilter,filterViews,developerMetadata,rowGroups,columnGroups,data(startRow,startColumn,rowData(values(userEnteredValue,userEnteredFormat,dataValidation,note,textFormatRuns,chipRuns,effectiveValue)),rowMetadata(pixelSize,hiddenByUser,developerMetadata),columnMetadata(pixelSize,hiddenByUser,developerMetadata)))';
  let reads=0,lastRead=0,lastBodyLength=0;
  function get(range) {
    if(++reads>96)throw Error('column_cutover_read_budget');
    // Full CellData is much larger than values. Keep requests below the
    // per-user read rate while bounded subdivision reduces oversized bodies.
    const wait=1200-(Date.now()-lastRead);if(wait>0)Utilities.sleep(wait);
    lastRead=Date.now();
    const response=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+'?prettyPrint=false&ranges='+encodeURIComponent(range)+'&fields='+encodeURIComponent(fields),
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(response.getResponseCode()!==200) {
      if(adaptive)throw Error(receiptReviewReadDiagnostic_(response));
      throw Error('column_cutover_read_unknown');
    }
    const text=response.getContentText();lastBodyLength=text.length;let value;
    // Only successful read responses can be subdivided. Never retry a write,
    // network failure, HTTP rejection or a single-row malformed response.
    if(text.length>8000000)return null;
    try{value=JSON.parse(text);}catch(error){if(error instanceof SyntaxError)return null;throw error;}
    if(value.spreadsheetId!==c.spreadsheet_id || value.sheets?.length!==1 || value.sheets[0].properties?.sheetId!==sheet.getSheetId())throw Error('column_cutover_binding');
    return value.sheets[0];
  }
  const probe=get("'確認'!A1:A1");if(!probe)throw Error('column_cutover_read_unknown');
  const p=probe.properties,g=p.gridProperties;
  if(p.title!=='確認' || !Number.isInteger(g.columnCount) || (capacity?(g.columnCount<2 || g.columnCount>512 || g.columnCount*g.rowCount>750000):g.columnCount!==112) ||
     !Number.isInteger(g.rowCount) || g.rowCount<REVIEW_COLUMN_LAYOUT_V1.fields.length || g.rowCount>(capacity?2000:1000))
    throw Error('column_cutover_layout');
  const cells=Array.from({length:g.rowCount},()=>Array.from({length:g.columnCount},()=>({}))),
    rows=Array.from({length:g.rowCount},()=>({})),cols=Array.from({length:g.columnCount},()=>({}));
  const metadata=Object.fromEntries(Object.entries(probe).filter(([k])=>!['properties','data'].includes(k)));
  const step=Math.max(1,Math.floor(16000/g.columnCount));
  let last='',number=g.columnCount;while(number){number--;last=String.fromCharCode(65+number%26)+last;number=Math.floor(number/26);}
  function collect(start,end) {
    const part=get("'確認'!A"+(start+1)+':'+last+end);
    if(!part) {
      if(end-start<=1)throw Error('column_cutover_read_unknown');
      const middle=start+Math.floor((end-start)/2);collect(start,middle);return collect(middle,end);
    }
    if(receiptCanonical_(part.properties)!==receiptCanonical_(p) ||
       receiptCanonical_(Object.fromEntries(Object.entries(part).filter(([k])=>!['properties','data'].includes(k))))!==receiptCanonical_(metadata))
      throw Error('column_cutover_concurrent_edit');
    for(const block of part.data || []) {
      const sr=block.startRow || 0,sc=block.startColumn || 0;
      (block.rowData || []).forEach((row,i)=>(row.values || []).forEach((cell,j)=>{cells[sr+i][sc+j]=cell;}));
      (block.rowMetadata || []).forEach((v,i)=>{rows[sr+i]=v;});
      (block.columnMetadata || []).forEach((v,i)=>{cols[sc+i]=v;});
    }
    return {rows:end-start,length:lastBodyLength};
  }
  const maxStep=Math.max(step,Math.floor(32000/g.columnCount));
  let next=step;
  for(let start=0;start<g.rowCount;) {
    const end=Math.min(g.rowCount,start+next),sample=collect(start,end);
    if(adaptive)next=Math.max(1,Math.min(maxStep,2*sample.rows,Math.floor(sample.rows*6400000/Math.max(1,sample.length))));
    start=end;
  }
  // Derived steps consume the full grid and writable runs, not a second scalar matrix.
  const answer={source:{spreadsheet_id:c.spreadsheet_id,properties:p,sheet_metadata:metadata,row_metadata:rows,column_metadata:cols,
    cells:receiptColumnCellRuns_(cells,p.sheetId,adaptive,check)}};
  if(!adaptive)answer.values=cells.map(row=>row.map(receiptColumnEffectiveValue_));
  if(capacity)answer.before={spreadsheet_id:c.spreadsheet_id,properties:p,cells,row_metadata:rows,column_metadata:cols,sheet_metadata:metadata};
  return answer;
}
function receiptColumnCutoverTarget_(archive,source) {
  const m=REVIEW_COLUMN_LAYOUT_V1,target=m.fields.map(([label])=>[{userEnteredValue:{stringValue:label}}]);
  for(const item of archive.cases) {
    const e=receiptReviewCase_(item.entry),values=receiptColumnTo_(item.logical,e);
    m.fields.forEach(([,key],r)=>{
      const index=Number.isInteger(key)?key<112?key:null:
        key==='purpose'?98:e.schema===PURPOSE_SCHEMA?({date:99,merchant:100,amount:101})[key]??null:key==='amount'?3:null;
      let cell={};
      if(index!==null) {
        const matches=source.cells.filter(x=>{const range=x.repeatCell?.range;return range && range.startRowIndex<=item.source_row && item.source_row<range.endRowIndex && range.startColumnIndex<=index && index<range.endColumnIndex;});
        if(matches.length!==1)throw Error('column_cutover_restore_binding');
        cell=JSON.parse(JSON.stringify(matches[0].repeatCell.cell));
      }
      cell.userEnteredValue=receiptColumnLiteral_(values[r]);target[r].push(cell);
    });
  }
  return target;
}
function receiptColumnCutoverStructure_(archive,source) {
  const sid=source.properties.sheetId,guards=new Set((source.sheet_metadata.protectedRanges || []).map(r=>r.protectedRangeId));
  for(const request of archive.structure_requests) {
    if(request.createDeveloperMetadata) {
      const d=request.createDeveloperMetadata.developerMetadata,r=d.location?.dimensionRange;
      if(d.metadataKey!==REVIEW_COLUMN_METADATA || d.visibility!=='DOCUMENT' ||
         !archive.cases.some(x=>x.entry.case_id===d.metadataValue) || r?.sheetId!==sid || r.dimension!=='COLUMNS' ||
         r.startIndex<1 || r.endIndex!==r.startIndex+1 || r.endIndex>archive.cases.length+1)throw Error('column_cutover_structure');
    } else if(request.updateProtectedRange) {
      const u=request.updateProtectedRange,p=u.protectedRange;
      if(u.fields!=='range,unprotectedRanges' || !guards.has(p.protectedRangeId) || p.range?.sheetId!==sid ||
         (p.unprotectedRanges || []).some(r=>r.sheetId!==sid) || Object.keys(p).some(k=>!['protectedRangeId','range','unprotectedRanges'].includes(k)))
        throw Error('column_cutover_structure');
    } else if(request.deleteDimensionGroup) {
      const r=request.deleteDimensionGroup.range;
      if(![...(source.sheet_metadata.rowGroups || []),...(source.sheet_metadata.columnGroups || [])].some(g=>receiptCanonical_(g.range)===receiptCanonical_(r)))throw Error('column_cutover_structure');
    } else throw Error('column_cutover_structure');
  }
}
function receiptColumnRestoreRequests_(source,rows) {
  const sid=source.properties.sheetId,g=source.properties.gridProperties,s=rows.sheetStructure;
  const tags=rows.columnTags || [],groups=s.rowGroups || [],expected=receiptColumnGroups_(sid,rows,true).filter(r=>r.addDimensionGroup).map(r=>r.addDimensionGroup.range);
  if(tags.length!==rows.columnBindings.size || tags.some(d=>d.metadataKey!==REVIEW_COLUMN_METADATA || ![...rows.columnBindings.values()].includes(d.metadataId)) ||
     groups.length!==expected.length || (s.columnGroups || []).length || groups.some(x=>x.depth!==1 || !expected.some(r=>receiptCanonical_(r)===receiptCanonical_(x.range))))
    throw Error('column_restore_structure_changed');
  const out=[...[...rows.columnBindings.values()].sort((a,b)=>a-b).map(metadataId=>({deleteDeveloperMetadata:{dataFilter:{developerMetadataLookup:{metadataId}}}})),
    ...groups.map(x=>({deleteDimensionGroup:{range:x.range}})),
    {repeatCell:{range:{sheetId:sid,startRowIndex:0,endRowIndex:g.rowCount,startColumnIndex:0,endColumnIndex:g.columnCount},cell:{},fields:REVIEW_COLUMN_CELL_FIELDS.join(',')}},
    ...source.cells];
  for(const [dimension,values] of [['ROWS',source.row_metadata],['COLUMNS',source.column_metadata]]) {
    let start=0;
    const writable=value=>Object.fromEntries(['pixelSize','hiddenByUser'].filter(k=>Object.prototype.hasOwnProperty.call(value,k)).map(k=>[k,value[k]]));
    while(start<values.length) {
      const properties=writable(values[start]);let end=start+1;
      while(end<values.length && receiptCanonical_(writable(values[end]))===receiptCanonical_(properties))end++;
      out.push({updateDimensionProperties:{range:{sheetId:sid,dimension,startIndex:start,endIndex:end},properties,fields:'pixelSize,hiddenByUser'}});start=end;
    }
  }
  for(const guard of source.sheet_metadata.protectedRanges || [])out.push({updateProtectedRange:{
    protectedRange:Object.fromEntries(['protectedRangeId','range','unprotectedRanges'].filter(k=>Object.prototype.hasOwnProperty.call(guard,k)).map(k=>[k,guard[k]])),fields:'range,unprotectedRanges'}});
  for(const group of [...(source.sheet_metadata.rowGroups || []),...(source.sheet_metadata.columnGroups || [])].sort((a,b)=>a.depth-b.depth))
    out.push({addDimensionGroup:{range:group.range}},{updateDimensionGroup:{dimensionGroup:group,fields:'collapsed'}});
  out.push({updateSheetProperties:{properties:{sheetId:sid,gridProperties:{frozenRowCount:g.frozenRowCount || 0,frozenColumnCount:g.frozenColumnCount || 0}},fields:'gridProperties.frozenRowCount,gridProperties.frozenColumnCount'}});
  for(const request of source.cells) {
    const u=request.repeatCell,link=u.cell.userEnteredFormat?.textFormat?.link;
    if(link)out.push({repeatCell:{range:u.range,cell:{userEnteredFormat:{textFormat:{link}}},fields:'userEnteredFormat.textFormat.link'}});
  }
  return out;
}
function receiptHostedColumnCutover(command) {
  const action='column_cutover';receiptHostedTrace_(action,'before_lock');
  const result=receiptSheetsLocked_(()=>{
    receiptHostedTrace_(action,'locked');
    const c=receiptReviewConfig_(),props=PropertiesService.getScriptProperties();
    if(typeof command?.action==='string' && command.action.startsWith('capacity_'))return receiptCapacityCommand_(command,c,props);
    if(!command || !purposeKeys_(command,['action','record_digest','file_id','payload_sha256']) ||
       !['pause','apply','finish','resume','restore_pause','restore','restore_finish','restore_resume','no_effect_finish','no_effect_resume'].includes(command.action) ||
       !/^[a-f0-9]{64}$/.test(command.record_digest) || !/^[A-Za-z0-9_-]{10,150}$/.test(command.file_id) || !/^[a-f0-9]{64}$/.test(command.payload_sha256))
      throw Error('column_cutover_requires_off');
    const noEffect=command.action.startsWith('no_effect_'),restoring=command.action.startsWith('restore'),fence=(restoring?'column_restore:':'column_cutover:')+command.record_digest;
    const pause=['pause','restore_pause'].includes(command.action),resume=['resume','restore_resume'].includes(command.action),off=[null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED));
    const columnExpected=restoring?!['restore_finish','restore_resume'].includes(command.action):!['pause','apply'].includes(command.action);
    if(noEffect?(receiptColumnActive_() || c.enabled || !off || props.getProperty(REVIEW_STOP)!==(command.action==='no_effect_finish'?fence:null)):
      receiptColumnActive_()!==columnExpected || (pause? !c.enabled || props.getProperty(REVIEW_REGISTER_ALLOWED)!=='true' || props.getProperty(REVIEW_STOP):
       resume? c.enabled || !off || props.getProperty(REVIEW_STOP):
       c.enabled || !off || (['apply','restore'].includes(command.action)?!!props.getProperty(REVIEW_STOP):props.getProperty(REVIEW_STOP)!==fence)))throw Error('column_cutover_fence');
    receiptHostedTrace_(action,'read_native');
    const response=UrlFetchApp.fetch('https://www.googleapis.com/drive/v3/files/'+command.file_id+'?alt=media',
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(response.getResponseCode()!==200)throw Error('column_cutover_archive_unknown');
    const text=response.getContentText();
    if(text.length>1000000 || receiptSheetsHash_(text)!==command.payload_sha256)throw Error('column_cutover_archive_unknown');
    const root=receiptStorageDecodeRoot_(text),operation=root.receipt_review_column_cutover_history?.[command.record_digest],state=root.receipt_hosted_v1;
    receiptHostedTrace_(action,'read_native_done');
    if(root.manifest?.owner_email!==c.owner_email || !operation || operation.phase!==({pause:'started',apply:'started',finish:'verified',resume:'restart_started',
       restore_pause:'restore_started',restore:'restore_started',restore_finish:'restore_verified',restore_resume:'restore_restart_started',
       no_effect_finish:'started',no_effect_resume:'started'})[command.action] ||
       receiptSheetsHash_(receiptCanonical_(operation.config))!==command.record_digest || state?.enabled!==true ||
       state.financial_write_enabled!==false || state.stopped!==false || !state.records || Array.isArray(state.records) || !state.requests || Array.isArray(state.requests) ||
       Object.values(state.requests).some(r=>r.state==='started' || r.posting && r.posting.phase!=='complete'))throw Error('column_cutover_native_binding');
    const archive=receiptColumnArchiveUnpack_(operation.archive_packed),config=operation.config,source=JSON.parse(archive.source_json);
    if(archive.schema!=='receipt-review-column-cutover-v1' || config.schema!==archive.schema ||
       config.native_file_id!==command.file_id || config.spreadsheet_id!==c.spreadsheet_id || config.owner_quiescence_confirmed!==true ||
       config.layout_digest!==REVIEW_COLUMN_LAYOUT_V1.digest || archive.record.layout_digest!==config.layout_digest ||
       receiptSheetsHash_(archive.source_json)!==config.source_digest || archive.source_digest!==config.source_digest || source.spreadsheet_id!==c.spreadsheet_id ||
       receiptSheetsHash_(receiptCanonical_(archive.cases.map(x=>[x.entry.case_id,x.entry.request_id])))!==config.cases_digest ||
       receiptSheetsHash_(receiptCanonical_(archive.catalog_rows))!==config.catalog_digest ||
       receiptSheetsHash_(receiptCanonical_(archive.request_rows))!==config.requests_digest)throw Error('column_cutover_archive_binding');
    if(!['already_off','pause_and_resume'].includes(config.receiver_lifecycle) || (pause || resume) && config.receiver_lifecycle!=='pause_and_resume' || props.getProperty('RECEIPT_GITHUB_TOKEN')!==null)throw Error('column_cutover_lifecycle');
    if(restoring && (operation.readback?.verified!==true || operation.restoration?.approval?.record_digest!==command.record_digest ||
       typeof operation.restoration.approval.approval_reference!=='string' || !operation.restoration.approval.approval_reference || operation.restoration.complete))
      throw Error('column_restore_not_completed_cutover');
    const ss=SpreadsheetApp.openById(c.spreadsheet_id),sheet=ss.getSheetByName('確認'),ports=receiptReviewPorts_(c);
    if(ss.getOwner()?.getEmail()!==c.owner_email || ss.getEditors().some(user=>user.getEmail()!==c.owner_email))throw Error('column_cutover_editors_changed');
    if(sheet.getSheetId()!==source.properties.sheetId || archive.record.sheet_id!==sheet.getSheetId() ||
       receiptCanonical_(ports.readCases())!==receiptCanonical_(archive.catalog_rows) ||
       receiptCanonical_(ports.readRequests())!==receiptCanonical_(archive.request_rows))throw Error('column_cutover_history_changed');
    if(noEffect) {
      const reconciliation=root.receipt_review_column_no_effect_history?.[command.record_digest],approval=reconciliation?.approval;
      const expectedPhase=command.action==='no_effect_finish'?'started':'verified';
      if(config.receiver_lifecycle!=='pause_and_resume' || reconciliation?.phase!==expectedPhase ||
         !purposeKeys_(approval,['schema','record_digest','operation_digest','failed_run_id','approval_reference']) ||
         approval.schema!=='receipt-column-no-effect-v1' || approval.record_digest!==command.record_digest ||
         !/^[1-9][0-9]{0,19}$/.test(approval.failed_run_id) || typeof approval.approval_reference!=='string' || !approval.approval_reference ||
         approval.operation_digest!==receiptSheetsHash_(receiptCanonical_(operation)) || reconciliation.operation_digest!==approval.operation_digest ||
         reconciliation.historical_unrelated_sha256!==receiptSheetsHash_(receiptCanonical_(operation.unrelated_before)) ||
         reconciliation.unrelated_sha256!==receiptSheetsHash_(receiptCanonical_(reconciliation.unrelated_before)) ||
         !['financial_sha256','financial_metadata_sha256'].every(k=>/^[a-f0-9]{64}$/.test(reconciliation.unrelated_before?.[k]) && /^[a-f0-9]{64}$/.test(operation.unrelated_before?.[k])) ||
         receiptCanonical_(Object.fromEntries(Object.entries(reconciliation.unrelated_before || {}).filter(([k])=>!['financial_sha256','financial_metadata_sha256'].includes(k))))!==
           receiptCanonical_(Object.fromEntries(Object.entries(operation.unrelated_before || {}).filter(([k])=>!['financial_sha256','financial_metadata_sha256'].includes(k)))) ||
         receiptCanonical_(reconciliation.legacy_readback)!==receiptCanonical_({verified:true,source_digest:config.source_digest,cases:archive.cases.length,new_uuids:0,financial_write_count:0}) ||
         receiptCanonical_(receiptColumnLegacyBackup_(c).source)!==receiptCanonical_(source))throw Error('column_no_effect_reconciliation_changed');
      if(command.action==='no_effect_finish') {
        props.deleteProperty(REVIEW_STOP);
        return {record_digest:command.record_digest,no_effect_verified:true,financial_write_count:0};
      }
      receiptReviewRegistrationEnableCore_();receiptHostedStartCore_();
      return {record_digest:command.record_digest,receiver_resumed:true,financial_write_count:0};
    }
    if(pause) {
      if(restoring)receiptColumnRestoreInputs_(ss,ports,archive);
      receiptReviewRegistrationDisableCore_();receiptReviewStopCore_();
      return {record_digest:command.record_digest,receiver_paused:true,financial_write_count:0};
    }
    if(restoring) {
      if(command.action==='restore') {
        const rows=receiptColumnRestoreInputs_(ss,ports,archive),requests=receiptColumnRestoreRequests_(source,rows);
        props.setProperty(REVIEW_STOP,fence);receiptHostedTrace_(action,'write');receiptReviewSendRequests_(requests,c);
        props.deleteProperty(REVIEW_COLUMN_PROPERTY);receiptHostedTrace_(action,'write_done');
        if(receiptCanonical_(receiptColumnLegacyBackup_(c).source)!==receiptCanonical_(source))throw Error('column_restore_readback_unknown');
        return {record_digest:command.record_digest,cases:archive.cases.length,financial_write_count:0};
      }
      if(operation.restoration.readback?.verified!==true || receiptCanonical_(receiptColumnLegacyBackup_(c).source)!==receiptCanonical_(source))
        throw Error('column_restore_readback_unknown');
      if(resume) {
        receiptReviewRegistrationEnableCore_();receiptHostedStartCore_();
        return {record_digest:command.record_digest,receiver_resumed:true,financial_write_count:0};
      }
      props.deleteProperty(REVIEW_STOP);
      return {record_digest:command.record_digest,verified:true,financial_write_count:0};
    }
    if(command.action==='finish' || resume) {
      if(operation.readback?.verified!==true)throw Error('column_cutover_readback_missing');
      const actual=receiptColumnVerifyControls_(ss,ports),byId=new Map(actual.filter(r=>r[0]).map(r=>[r[0],r]));
      const inputs=row=>row?.filter((_,i)=>![4,5,6].includes(i));
      if(byId.size!==archive.cases.length || archive.cases.some(x=>receiptCanonical_(inputs(byId.get(x.entry.case_id)) || null)!==receiptCanonical_(inputs(x.logical))))
        throw Error('column_cutover_input_changed');
      if(resume) {
        receiptReviewRegistrationEnableCore_();receiptHostedStartCore_();
        return {record_digest:command.record_digest,receiver_resumed:true,financial_write_count:0};
      }
      props.deleteProperty(REVIEW_STOP);
      return {record_digest:command.record_digest,verified:true,financial_write_count:0};
    }
    receiptColumnCutoverStructure_(archive,source);
    receiptHostedTrace_(action,'read_ui');const fresh=receiptColumnLegacyBackup_(c);
    if(receiptCanonical_(fresh.source)!==receiptCanonical_(source))throw Error('column_cutover_preimage_changed');
    for(const item of archive.cases) {
      const logical=receiptColumnExpand_(fresh.values[item.source_row],item.entry);
      if(receiptCanonical_(logical)!==receiptCanonical_(item.logical))throw Error('column_cutover_input_changed');
    }
    const target=receiptColumnCutoverTarget_(archive,source),m=REVIEW_COLUMN_LAYOUT_V1,g=source.properties.gridProperties;
    const requests=[{repeatCell:{range:{sheetId:sheet.getSheetId(),startRowIndex:0,endRowIndex:g.rowCount,startColumnIndex:0,endColumnIndex:g.columnCount},cell:{},fields:REVIEW_COLUMN_CELL_FIELDS.join(',')}},
      {updateCells:{range:{sheetId:sheet.getSheetId(),startRowIndex:0,endRowIndex:target.length,startColumnIndex:0,endColumnIndex:archive.cases.length+1},
        rows:target.map(values=>({values})),fields:REVIEW_COLUMN_CELL_FIELDS.join(',')}},...archive.structure_requests,
      ...receiptColumnStyleRequests_(sheet.getSheetId(),archive.cases.length+1),...receiptColumnGroups_(sheet.getSheetId(),archive.cases.map(x=>x.logical),true),
      ...receiptColumnLinkRequests_(sheet.getSheetId(),target)];
    if(receiptCanonical_(receiptReviewConfig_())!==receiptCanonical_(c) || ![null,'false'].includes(props.getProperty(REVIEW_REGISTER_ALLOWED)) || props.getProperty(REVIEW_STOP) || receiptColumnActive_())
      throw Error('column_cutover_configuration_changed');
    props.setProperty(REVIEW_STOP,fence);
    receiptHostedTrace_(action,'write');receiptReviewSendRequests_(requests,c); // One attempt. A lost response keeps the durable STOP.
    receiptHostedTrace_(action,'write_done');
    props.setProperty(REVIEW_COLUMN_PROPERTY,JSON.stringify({schema:m.schema,digest:m.digest}));
    // One REST view under this ScriptLock, not a full catalog/UI reread per
    // case. Registration is OFF and the approved owner window is quiescent.
    // The final independent reader still detects any move/control race.
    const shared={rows:receiptColumnRead_(c,sheet,archive.cases.map(x=>x.entry)),registered:new Set(archive.request_rows.slice(1).map(r=>r[0])),formulaData:[]};
    receiptHostedTrace_(action,'decorate');for(const item of archive.cases)receiptColumnDecorate_(ss,0,item.entry,ports,false,shared);
    receiptColumnFilteredWrite_(c,shared.formulaData,'USER_ENTERED');
    receiptHostedTrace_(action,'verify_ui');
    const actual=receiptColumnVerifyControls_(ss,ports),byId=new Map(actual.filter(r=>r[0]).map(r=>[r[0],r]));
    const inputs=row=>row.filter((_,i)=>![4,5,6].includes(i));
    if(byId.size!==archive.cases.length || archive.cases.some(x=>receiptCanonical_(inputs(byId.get(x.entry.case_id)))!==receiptCanonical_(inputs(x.logical))))
      throw Error('column_cutover_readback_unknown');
    return {record_digest:command.record_digest,cases:archive.cases.length,financial_write_count:0};
  });
  receiptHostedTrace_(action,'after_lock');return result;
}
function receiptColumnRestoreInputs_(ss,ports,archive) {
  const rows=receiptColumnVerifyControls_(ss,ports),byId=new Map(rows.filter(r=>r[0]).map(r=>[r[0],r])),inputs=row=>row?.filter((_,i)=>![4,5,6].includes(i));
  if(byId.size!==archive.cases.length || archive.cases.some(x=>receiptCanonical_(inputs(byId.get(x.entry.case_id)) || null)!==receiptCanonical_(inputs(x.logical))))
    throw Error('column_restore_new_input_or_state');
  return rows;
}
