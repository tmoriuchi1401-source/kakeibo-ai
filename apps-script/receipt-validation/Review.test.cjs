// Execute the real PR-B Apps Script with fake storage/services. No network.
const fs=require('node:fs'),vm=require('node:vm'),{createHash}=require('node:crypto'),zlib=require('node:zlib');
const input=JSON.parse(fs.readFileSync(0,'utf8')),clone=x=>JSON.parse(JSON.stringify(x));
const config={enabled:true,folder_id:'synthetic-folder-b',owner_email:'owner@synthetic.invalid',
  repository:'tmoriuchi1401-source/kakeibo-ai',script_id:'synthetic-script-b',spreadsheet_id:'synthetic-sheet-b',...input.config};
const properties={...(input.properties_full_snapshot?{}:{RECEIPT_REVIEW_CONFIG_JSON:JSON.stringify(config),
  RECEIPT_REVIEW_REGISTER_ENABLED:'true'}),...input.properties};
if(input.config && !input.properties_full_snapshot)properties.RECEIPT_REVIEW_CONFIG_JSON=JSON.stringify(config);
let propertyGets=0;
const props={getProperty:k=>{propertyGets++;return properties[k]??null;},getProperties:()=>clone(properties),setProperty:(k,v)=>{properties[k]=v;},deleteProperty:k=>{delete properties[k];}};
let locked=false,writes=0,gateGets=0,driveGets=0,captures=0,decorations=0,validationCount=0,restGets=0,spreadsheetReads=0;
const diagnostics=[],traces=[],cache=new Map(),gridReads=[],gridResponseSizes=[],sleeps=[];
const formulas=[],batches=[],hiddenColumns=[],clearedValidations=[],notes=[],checkboxes=[];
const formulaCells=input.formula_cells?clone(input.formula_cells):null;
let cases=clone(input.cases || [['case_id','source_id','source_version','source_sha256','case_json','case_digest','request_id']]);
let requests=clone(input.requests || [['request_id','receipt_id','source_id','source_version','source_sha256','snapshot_json','snapshot_digest','status','validation_result','updated_at']]);
let ui=clone(input.ui || []);
let columnGrid=input.column_grid?clone(input.column_grid):null;
let columnCells=clone(input.column_cells || {});
let columnMetadata=clone(input.column_metadata || []);
columnMetadata.forEach(d=>{d.location.locationType??='COLUMN';});
let currentGridRows=input.column_grid_properties?.rowCount??input.grid_rows??1000;
let columnRowMetadata=clone(input.column_row_metadata || Array.from({length:currentGridRows},()=>({})));
let columnColumnMetadata=clone(input.column_column_metadata || Array.from({length:input.ui_width??112},()=>({})));
let columnGridProperties=clone(input.column_grid_properties || {frozenRowCount:columnGrid?2:1,frozenColumnCount:1});
let columnRowGroups=clone(input.column_row_groups || []);
let protections=clone(input.protections || []);
// Native sibling adjacency, observed with the real Sheets API. This fixture
// models that boundary only; it is not a complete Google group implementation.
function addSiblingGroup(groups,range) {
  const merged=clone(range);let joined=true;
  while(joined) {
    joined=false;
    for(let i=groups.length-1;i>=0;i--) {
      const g=groups[i],r=g.range;
      if(g.depth===1 && r.sheetId===merged.sheetId && r.dimension===merged.dimension &&
         (r.endIndex===merged.startIndex || r.startIndex===merged.endIndex)) {
        merged.startIndex=Math.min(r.startIndex,merged.startIndex);merged.endIndex=Math.max(r.endIndex,merged.endIndex);
        groups.splice(i,1);joined=true;
      }
    }
  }
  groups.push({range:merged,depth:1,collapsed:false});
}
function groupAt(groups,wanted) {
  return groups.find(g=>g.depth===wanted.depth && ['sheetId','dimension','startIndex','endIndex'].every(k=>g.range[k]===wanted.range[k]));
}
function patchCellMasked(cell,patch,mask) {
  for(const field of mask.split(',')) {
    const path=field.split('.');let target=cell,from=patch;
    for(const p of path.slice(0,-1)){target=target[p]??={};from=from?.[p];}
    const last=path.at(-1);if(from && Object.hasOwn(from,last))target[last]=clone(from[last]);else delete target[last];
  }
  if(cell.dataValidation?.condition?.type==='BOOLEAN')delete cell.dataValidation.showCustomUi;
  if(input.model_dropdown_presentation && cell.dataValidation?.condition?.type==='ONE_OF_LIST' &&
     cell.dataValidation.showCustomUi===true && !Object.hasOwn(cell.dataValidation,'customUiMode'))cell.dataValidation.customUiMode='ARROW';
  // The documented modern RGB style is also exposed through the deprecated
  // RGB alias on subsequent REST reads. Both represent the same generated fill.
  if(mask.split(',').includes('userEnteredFormat.backgroundColorStyle') && cell.userEnteredFormat?.backgroundColorStyle?.rgbColor)
    cell.userEnteredFormat.backgroundColor=clone(cell.userEnteredFormat.backgroundColorStyle.rgbColor);
  // Optional real-API representation observed after a generated background
  // update: the RGB style alias follows that background. No other mask grows.
  if(input.model_color_alias && mask.split(',').includes('userEnteredFormat.backgroundColor') && cell.userEnteredFormat?.backgroundColor)
    cell.userEnteredFormat.backgroundColorStyle={rgbColor:clone(cell.userEnteredFormat.backgroundColor)};
  if(mask.split(',').some(k=>['textFormatRuns','chipRuns'].includes(k)) && cell.userEnteredFormat?.textFormat)
    delete cell.userEnteredFormat.textFormat.link;
  return cell;
}
let columnMoved=false;
function moveColumnFixture() {
  if(columnMoved)return;columnMoved=true;
  for(const row of columnGrid){const old=row[1]??'';row[1]=row[2]??'';row[2]=old;}
  const moved={};
  for(const [key,value] of Object.entries(columnCells)) {
    const [r,c]=key.split(':').map(Number);moved[r+':'+(c===2?3:c===3?2:c)]=value;
  }columnCells=moved;
  for(const tag of columnMetadata){const range=tag.location.dimensionRange;
    if(range.startIndex===1 || range.startIndex===2){range.startIndex=range.startIndex===1?2:1;range.endIndex=range.startIndex+1;}}
}
let currentUiWidth=input.ui_width??Math.max(98,...ui.map(r=>r.length)),uiHeaders=Array(98).fill('header');
const uiWidth=()=>currentUiWidth;
let tax=clone(input.tax || [['correction_id','request_id','snapshot_digest','correction_no','event','payload_json','payload_digest','created_at']]);
let taxExists=!!input.tax;
let policy=clone(input.policy || [['request_id','snapshot_digest','validator_revision','original_result_digest','result_json','result_digest','created_at']]);
let policyExists=!!input.policy;
function put(changes) {
  writes++;
  if(input.fault==='before')throw Error('lost before write');
  for(const change of changes){
    const table=change.tab==='_receipt_cases'?cases:change.tab==='_receipt_requests'?requests:change.tab==='_receipt_tax_corrections'?tax:change.tab==='_receipt_policy_reviews'?policy:ui;
    const offset=change.tab==='確認'?2:1,index=change.row-offset;
    if(index>table.length)throw Error('gap');
    if(index===table.length)table.push([]);
    table[index].splice(change.column||0,change.values.length,...clone(change.values));
  }
  if(input.tax_recalc && (tax.length>1 || policy.length>1) && ui.length)ui[0][6]='calculated-tax-result';
  if(input.fault==='after')throw Error('lost after write');
}
const names=['確認','_receipt_cases','_receipt_requests','_receipt_tax_corrections','_receipt_policy_reviews'];
const sheetId=name=>input.sheet_ids?.[name]??names.indexOf(name)+1;
const sheetName=id=>names.find(name=>sheetId(name)===id);
function sheet(name) {
  if(name==='_receipt_tax_corrections' && !taxExists)return null;
  if(name==='_receipt_policy_reviews' && !policyExists)return null;
  const table=()=>name==='確認'?[uiHeaders,...ui]:name==='_receipt_cases'?cases:name==='_receipt_tax_corrections'?tax:name==='_receipt_policy_reviews'?policy:requests;
  const cached=()=>{
    spreadsheetReads++;
    if(!input.stale_spreadsheet)return table();
    if(!cache.has(name))cache.set(name,clone(table()));
    return cache.get(name);
  };
  return {getSheetId:()=>sheetId(name),getLastRow:()=>cached().length,getMaxRows:()=>name==='確認'?currentGridRows:1000,getMaxColumns:()=>name==='確認'?uiWidth():26,
    hideSheet:()=>{},protect:()=>({getEditors:()=>[],removeEditors:()=>{},canDomainEdit:()=>false}),
    hideColumns:(start,count=1)=>hiddenColumns.push([start,count]),
    getRange:(r,c,n=1,w=1)=>({getValues:()=>Array.from({length:n},(_,i)=>Array.from({length:w},(_,j)=>cached()[r+i-1]?.[c+j-1]??'')),
      setDataValidation:()=>{validationCount++;},setFormulas:values=>formulas.push(...values[0]),
      getFormula:()=>{const value=formulaCells?.[r+':'+c]??cached()[r-1]?.[c-1];return typeof value==='string' && value.startsWith('=')?value:'';},
      setFormula:value=>{if(input.fault==='setup')throw Error('setup interrupted');formulas.push(value);if(formulaCells)formulaCells[r+':'+c]=value;if(input.persist_formulas)cached()[r-1][c-1]=value;},setValue:()=>{},
      setValues:values=>{if(name==='_receipt_tax_corrections' && r===1)tax=clone(values);
        else if(name==='_receipt_policy_reviews' && r===1)policy=clone(values);else throw Error('unexpected setup write');},
      clearDataValidations:()=>clearedValidations.push([r,c]),setNote:value=>notes.push([r,c,value])})};
}
const validation={requireValueInList(){return this;},setAllowInvalid(){return this;},requireCheckbox(...args){checkboxes.push(args);return this;},build(){return {};}};
const ctx=vm.createContext({console:{warn:message=>diagnostics.push(JSON.parse(message)),info:message=>traces.push(JSON.parse(message))},PropertiesService:{getScriptProperties:()=>props},
  Session:{getEffectiveUser:()=>({getEmail:()=>input.owner_override || config.owner_email})},ScriptApp:{getScriptId:()=>config.script_id,
    getOAuthToken:()=> 'DUMMY',EventType:{ON_EDIT:'ON_EDIT'},getProjectTriggers:()=>input.no_trigger?[]:[{getHandlerFunction:()=> 'receiptReviewEdited',
      getTriggerSourceId:()=>config.spreadsheet_id,getEventType:()=> 'ON_EDIT',getUniqueId:()=> 'synthetic-trigger'}]},
  Utilities:{sleep:ms=>sleeps.push(ms),DigestAlgorithm:{SHA_256:'sha256'},Charset:{UTF_8:'utf8'},computeDigest:(_a,text)=>Array.from(createHash('sha256').update(Buffer.isBuffer(text)?text:typeof text==='string'?text:Buffer.from(text)).digest()),
    base64Decode:value=>Array.from(Buffer.from(value,'base64'),v=>v>127?v-256:v),newBlob:value=>({getBytes:()=>Array.from(Buffer.from(value),v=>v>127?v-256:v),getDataAsString:()=>Buffer.from(value).toString('utf8')}),
    ungzip:blob=>{const value=zlib.gunzipSync(Buffer.from(blob.getBytes()),{maxOutputLength:67108865});return {getBytes:()=>Array.from(value,v=>v>127?v-256:v),getDataAsString:()=>value.toString('utf8')};}},
  LockService:{getScriptLock:()=>({tryLock:()=>{if(locked || input.busy)return false;locked=true;return true;},releaseLock:()=>{locked=false;}})},
  SpreadsheetApp:{openById:()=>({getId:()=>config.spreadsheet_id,
    getOwner:()=>({getEmail:()=>input.sheet_owner || config.owner_email}),
    getEditors:()=> (input.sheet_editors || [config.owner_email]).map(email=>({getEmail:()=>email})),
    getSheetByName:sheet,insertSheet:name=>{
    if(name==='_receipt_tax_corrections' && !taxExists){taxExists=true;return sheet(name);}
    if(name==='_receipt_policy_reviews' && !policyExists){policyExists=true;return sheet(name);}
    throw Error('unexpected sheet create');
  }}),newDataValidation:()=>validation,flush:()=>{}},
  UrlFetchApp:{fetch:(url,options)=>{
    if(url.startsWith('https://www.googleapis.com/drive/v3/files/')) {
      driveGets++;
      const parsed=new URL(url),sid=decodeURIComponent(parsed.pathname.split('/').pop());
      if(sid===input.bootstrap_file_id && typeof input.bootstrap_state_text==='string') {
        if(options.method!=='get' || options.followRedirects!==false || parsed.searchParams.get('alt')!=='media')throw Error('forbidden bootstrap read');
        return {getResponseCode:()=>input.bootstrap_status??200,getContentText:()=>input.bootstrap_state_text};
      }
      if(input.drive_metadata_by_id?.[sid]) {
        if(options.method!=='get' || options.followRedirects!==false)throw Error('forbidden metadata read');
        if(parsed.searchParams.get('alt')==='media') {
          if(!input.drive_bytes_by_id?.[sid])throw Error('source bytes forbidden in metadata-only fixture');
          if(input.drive_fail_bytes_id===sid)throw Error('Synthetic backup read failed before any receiver change');
          return {getResponseCode:()=>200,getContent:()=>input.drive_bytes_by_id[sid],
            getContentText:()=>Buffer.from(input.drive_bytes_by_id[sid]).toString('utf8')};
        }
        return {getResponseCode:()=>200,getContentText:()=>JSON.stringify(input.drive_metadata_by_id[sid])};
      }
      const source=cases.slice(1).map(row=>JSON.parse(row[4]).source).find(s=>s && s.source_id===sid);
      if(!source || options.method!=='get' || options.followRedirects!==false)throw Error('forbidden source read');
      const fault=input.drive_fault;
      if(fault==='network')return {getResponseCode:()=>503};
      if(parsed.searchParams.get('alt')==='media')return {getResponseCode:()=>200,
        getContent:()=>fault==='hash'?Array.from(Buffer.from('changed')):(input.drive_bytes_by_id?.[sid] || input.drive_bytes || Array.from(Buffer.from(sid)))};
      const meta={id:sid,version:fault==='version' && driveGets>1?'13':input.drive_versions_by_id?.[sid] || input.drive_current_version || source.version,
        mimeType:source.mime_type,trashed:false,parents:[fault==='parent'?'other-folder':config.folder_id],
        owners:[{emailAddress:fault==='owner'?'other@synthetic.invalid':config.owner_email}]};
      return {getResponseCode:()=>200,getContentText:()=>JSON.stringify(meta)};
    }
    if(url.startsWith('https://sheets.googleapis.com/v4/spreadsheets/'+config.spreadsheet_id+'?')) {
      restGets++;
      if(input.read_http_fault)return {getResponseCode:()=>input.read_http_fault,getContentText:()=>JSON.stringify({error:{status:input.read_http_status || 'UNKNOWN',message:'private source and medical values must never escape'}})};
      if(options.method!=='get' || options.followRedirects!==false)throw Error('unsafe read HTTP');
      const query=new URL(url).searchParams,range=query.get('ranges');
      if(columnGrid && range?.startsWith("'確認'!")) {
        const m=/^'確認'!([A-Z]+)([0-9]+):([A-Z]+)([0-9]+)$/.exec(range);
        if(!m)throw Error('unbounded column read');
        const number=s=>[...s].reduce((n,c)=>n*26+c.charCodeAt(0)-64,0),start=number(m[1])-1,end=number(m[3]),firstRow=Number(m[2])-1,height=Number(m[4])-firstRow;
        gridReads.push({range,cells:(end-start)*height,compact:query.get('prettyPrint')==='false'});
        if(height>1 && input.grid_malformed_over_cells && (end-start)*height>input.grid_malformed_over_cells || input.grid_malformed_single_row && height===1 && end-start>1)
          return {getResponseCode:()=>200,getContentText:()=>'{"spreadsheetId":'};
        if(height>1 && input.grid_oversized_over_cells && (end-start)*height>input.grid_oversized_over_cells)
          return {getResponseCode:()=>200,getContentText:()=>'{"padding":"'+'.'.repeat(8000000)+'"}'};
        if((end-start)*height>49000 || height>2000 || end>uiWidth())throw Error('column read capacity');
        const rows=Array.from({length:height},(_,i)=>({values:Array.from({length:end-start},(_,j)=>{
          const value=columnGrid[firstRow+i]?.[start+j]??'',typed=value===''?{}:typeof value==='boolean'?{boolValue:value}:typeof value==='number'?{numberValue:value}:{stringValue:value};
          const cell={...clone(columnCells[(firstRow+i+1)+':'+(start+j+1)] || {})};
          if(input.omit_empty_effective_values && value==='')delete cell.effectiveValue;
          else cell.effectiveValue=typed;
          return cell;
        })}));
        const body={spreadsheetId:config.spreadsheet_id,
          sheets:[{properties:{sheetId:sheetId('確認'),title:input.grid_metadata_drift_after && gridReads.length>input.grid_metadata_drift_after?'Changed metadata':'確認',gridProperties:{rowCount:currentGridRows,columnCount:uiWidth(),...columnGridProperties}},protectedRanges:clone(protections),
            ...(input.column_tags_at_sheet?{developerMetadata:clone(columnMetadata)}:{}),...(columnRowGroups.length?{rowGroups:clone(columnRowGroups)}:{}),
            data:[{startRow:firstRow,startColumn:start,rowData:rows,rowMetadata:clone(columnRowMetadata.slice(firstRow,firstRow+height)),
              columnMetadata:columnColumnMetadata.slice(start,end).map((v,j)=>{
                const tags=columnMetadata.filter(d=>d.location.dimensionRange.startIndex===start+j);
                return {...clone(v),...(!input.column_tags_at_sheet && tags.length?{developerMetadata:clone(tags)}:{})};
              })}]}]};
        const compact=JSON.stringify(body);
        let rendered=compact;
        if(input.grid_render_pretty) {
          const pretty=JSON.stringify(body,null,2);
          rendered=query.get('prettyPrint')==='false'?compact:pretty;
          const limit=input.grid_response_byte_limit;
          const truncated=Number.isInteger(limit) && Buffer.byteLength(rendered)>limit;
          if(truncated)rendered=Buffer.from(rendered).subarray(0,limit).toString('utf8');
          gridResponseSizes.push({compact_bytes:Buffer.byteLength(compact),pretty_bytes:Buffer.byteLength(pretty),
            delivered_bytes:Buffer.byteLength(rendered),truncated});
        }
        return {getResponseCode:()=>input.rest_status??200,getContentText:()=>rendered};
      }
      const manual=/^'確認'!E([2-9][0-9]*):G\1$/.exec(range || '');
      if(manual) {
        const row=Number(manual[1]),values=[5,6,7].map(col=>({userEnteredValue:{formulaValue:
          input.manual_formula_fault?'=synthetic_wrong_formula':formulaCells?.[row+':'+col]??ui[row-2]?.[col-1]??''}}));
        return {getResponseCode:()=>200,getContentText:()=>JSON.stringify({spreadsheetId:config.spreadsheet_id,
          sheets:[{data:[{startRow:row-1,startColumn:4,rowData:[{values}]}]}]})};
      }
      const match=/^'([^']+)'!([A-Z]+)([0-9]+):([A-Z]+)([0-9]+)$/.exec(range || '');
      if(!match || !names.includes(match[1]))throw Error('unbounded or foreign range');
      const number=s=>Array.from(s).reduce((n,c)=>n*26+c.charCodeAt(0)-64,0);
      const name=match[1],firstCol=number(match[2])-1,firstRow=Number(match[3])-1,width=number(match[4]),lastRow=Number(match[5]);
      if(firstRow<0 || firstCol<0 || width> (name==='確認'?uiWidth():26) || lastRow>currentGridRows)throw Error('read range bound');
      let table=clone(name==='確認'?[uiHeaders,...ui]:name==='_receipt_cases'?cases:name==='_receipt_tax_corrections'?tax:name==='_receipt_policy_reviews'?policy:requests);
      if(writes && input.fault==='readback')throw Error('private');
      if(input.stale_rest && writes)table=clone(input.stale_rest[name] || table);
      return {getResponseCode:()=>input.rest_status??200,getContentText:()=>JSON.stringify({spreadsheetId:config.spreadsheet_id,
        sheets:[{properties:{sheetId:sheetId(name),title:name,gridProperties:{rowCount:name==='確認'?currentGridRows:1000,columnCount:name==='確認'?uiWidth():26,frozenRowCount:1,frozenColumnCount:1}},
          protectedRanges:writes && input.upgrade_protection_race?[{protectedRangeId:99}]:protections,
          data:[{startRow:firstRow,startColumn:firstCol,rowData:table.slice(firstRow,lastRow).map(row=>({values:row.slice(firstCol,width).map((value,n)=>{
            const typed=value===''?{}:typeof value==='boolean'?{boolValue:value}:typeof value==='number'?{numberValue:value}:{stringValue:value};
            const cell={effectiveValue:typed};
            if(value!=='')cell.userEnteredValue=typed;
            if(input.prefix_cell_metadata && n===7)Object.assign(cell,clone(input.prefix_cell_metadata));
            if(writes && n===7 && input.upgrade_prefix_race==='formula')cell.userEnteredValue={formulaValue:'="Changed formula"'};
            if(writes && n===7 && input.upgrade_prefix_race==='format')cell.userEnteredFormat={wrapStrategy:'CLIP'};
            return cell;
          })}))}]}]})};
    }
    if(url==='https://sheets.googleapis.com/v4/spreadsheets/'+config.spreadsheet_id+':batchUpdate') {
      if(options.method!=='post' || options.followRedirects!==false)throw Error('unsafe HTTP');
      const batch=JSON.parse(options.payload);batches.push(batch);
      if(input.batch_rejection)return {getResponseCode:()=>input.batch_rejection.http,getContentText:()=>input.batch_rejection.body};
      // Google's batch validates all group requests before applying any cell,
      // metadata or style write. Reject the historical adjacent-range batch.
      const trialGroups=clone(columnRowGroups);
      for(const r of batch.requests) {
        if(r.addDimensionGroup)addSiblingGroup(trialGroups,r.addDimensionGroup.range);
        if(r.deleteDimensionGroup) {
          const i=trialGroups.findIndex(g=>JSON.stringify(g.range)===JSON.stringify(r.deleteDimensionGroup.range));
          if(i>=0)trialGroups.splice(i,1);
        }
        if(r.updateDimensionGroup && !groupAt(trialGroups,r.updateDimensionGroup.dimensionGroup))throw Error('missing row group');
      }
      if(!columnGrid && batch.requests.some(r=>r.createDeveloperMetadata)) {
        // The real cutover projects the same tab, never a second UI book.
        columnGrid=Array.from({length:currentGridRows},(_,r)=>clone(r===0?uiHeaders:ui[r-1] || []));
        columnGrid.forEach((row,r)=>row.forEach((v,c)=>{if(v!=='')columnCells[(r+1)+':'+(c+1)]={userEnteredValue:typeof v==='boolean'?{boolValue:v}:typeof v==='number'?{numberValue:v}:{stringValue:v}};}));
      }
      if(columnGrid) {
        writes++;
        if(input.fault==='before')throw Error('lost before write');
        if(input.warning_fault && batch.requests.some(r=>r.updateProtectedRange)) {
          if(input.warning_fault==='reject')return {getResponseCode:()=>503,getContentText:()=>'{"error":{"status":"UNAVAILABLE"}}'};
          if(input.warning_fault==='move')moveColumnFixture();
        }
        if(input.column_move==='before_format' && batch.requests.some(r=>r.updateCells?.fields.includes('dataValidation')))moveColumnFixture();
        for(const request of batch.requests) {
          if(request.insertDimension) {
            const r=request.insertDimension.range;
            if(r.sheetId===sheetId('確認') && r.dimension==='ROWS') {
              if(!Number.isInteger(r.startIndex) || r.startIndex<0 || r.endIndex<=r.startIndex || r.startIndex>currentGridRows || columnRowGroups.length)
                throw Error('unsupported row insertion fixture');
              while(columnGrid.length<currentGridRows)columnGrid.push([]);
              const n=r.endIndex-r.startIndex;
              columnGrid.splice(r.startIndex,0,...Array.from({length:n},()=>[]));
              const inherited=columnRowMetadata[Math.max(0,r.startIndex-(request.insertDimension.inheritFromBefore?1:0))] || {};
              columnRowMetadata.splice(r.startIndex,0,...Array.from({length:n},()=>clone(inherited)));
              const shifted={};for(const [key,value]of Object.entries(columnCells)) {
                const [row,col]=key.split(':').map(Number);shifted[(row>r.startIndex?row+n:row)+':'+col]=value;
              }columnCells=shifted;currentGridRows+=n;columnGridProperties.rowCount=currentGridRows;continue;
            }
            if(r.sheetId!==sheetId('確認') || r.dimension!=='COLUMNS' || r.endIndex!==r.startIndex+1)throw Error('unexpected column insertion');
            columnGrid.forEach(row=>row.splice(r.startIndex,0,''));currentUiWidth++;
            const shifted={};for(const [key,value] of Object.entries(columnCells)) {
              const [row,col]=key.split(':').map(Number);shifted[row+':'+(col>r.startIndex?col+1:col)]=value;
            }columnCells=shifted;
            columnMetadata.forEach(d=>{const range=d.location.dimensionRange;if(range.startIndex>=r.startIndex){range.startIndex++;range.endIndex++;}});
          } else if(request.deleteDimension) {
            const r=request.deleteDimension.range;
            if(r.sheetId!==sheetId('確認') || r.dimension!=='ROWS' || columnRowGroups.length ||
               !Number.isInteger(r.startIndex) || r.startIndex<0 || r.endIndex<=r.startIndex || r.endIndex>currentGridRows)
              throw Error('unsupported row deletion fixture');
            const n=r.endIndex-r.startIndex;columnGrid.splice(r.startIndex,n);columnRowMetadata.splice(r.startIndex,n);
            const shifted={};for(const [key,value]of Object.entries(columnCells)) {
              const [row,col]=key.split(':').map(Number);
              if(row>r.startIndex && row<=r.endIndex)continue;
              shifted[(row>r.endIndex?row-n:row)+':'+col]=value;
            }
            columnCells=shifted;currentGridRows-=n;columnGridProperties.rowCount=currentGridRows;
          } else if(request.createDeveloperMetadata) {
            const d=clone(request.createDeveloperMetadata.developerMetadata);
            d.location.locationType='COLUMN';
            d.metadataId=Math.max(1000,...columnMetadata.map(d=>d.metadataId))+1;columnMetadata.push(d);
          } else if(request.deleteDeveloperMetadata) {
            const id=request.deleteDeveloperMetadata.dataFilter.developerMetadataLookup.metadataId;
            if(!columnMetadata.some(d=>d.metadataId===id))throw Error('missing metadata');columnMetadata=columnMetadata.filter(d=>d.metadataId!==id);
          } else if(request.deleteDimensionGroup) {
            const range=request.deleteDimensionGroup.range,index=columnRowGroups.findIndex(g=>JSON.stringify(g.range)===JSON.stringify(range));
            if(index<0)throw Error('missing group');columnRowGroups.splice(index,1);
          } else if(request.updateProtectedRange) {
            const u=request.updateProtectedRange,p=protections.find(p=>p.protectedRangeId===u.protectedRange.protectedRangeId);
            if(!p)throw Error('missing protection');patchCellMasked(p,u.protectedRange,u.fields);
            if(p.unprotectedRanges?.length===0)delete p.unprotectedRanges;
            if(input.warning_fault==='lost')throw Error('private lost warning response');
          } else if(request.repeatCell) {
            const u=request.repeatCell,r=u.range;
            if(r.sheetId!==sheetId('確認'))throw Error('foreign repeat');
            for(let row=r.startRowIndex??0;row<(r.endRowIndex??1000);row++)for(let col=r.startColumnIndex??0;col<(r.endColumnIndex??uiWidth());col++) {
              const key=(row+1)+':'+(col+1);if(!columnGrid[row])columnGrid[row]=[];
              const cell=columnCells[key] || {};
              patchCellMasked(cell,u.cell,u.fields);
              columnCells[key]=cell;
              if(u.fields.split(',').includes('userEnteredValue')) {
                const v=cell.userEnteredValue || {};if(!('formulaValue' in v))columnGrid[row][col]=v.stringValue??v.numberValue??v.boolValue??'';
              }
            }
          } else if(request.updateCells) {
            const u=request.updateCells;
            if(u.range.sheetId!==sheetId('確認')) {
              if(u.rows.length!==1)throw Error('unexpected hidden table shape');
              const table=sheetName(u.range.sheetId)==='_receipt_cases'?cases:requests,index=u.range.startRowIndex;
              if(index>table.length)throw Error('gap');if(index===table.length)table.push([]);
              table[index].splice(u.range.startColumnIndex||0,u.rows[0].values.length,...u.rows[0].values.map(v=>v.userEnteredValue.stringValue??v.userEnteredValue.numberValue??v.userEnteredValue.boolValue));
              continue;
            }
            for(let i=0;i<u.range.endRowIndex-u.range.startRowIndex;i++)for(let j=0;j<u.range.endColumnIndex-u.range.startColumnIndex;j++) {
              const cell=u.rows[i]?.values?.[j] || {};
              const r=u.range.startRowIndex+i,c=u.range.startColumnIndex+j,key=(r+1)+':'+(c+1);
              if(!columnGrid[r])columnGrid[r]=[];
              columnCells[key]=patchCellMasked(columnCells[key] || {},cell,u.fields);
              if(u.fields.includes('userEnteredValue')) {
                const v=cell.userEnteredValue || {};
                // Formula syntax is retained separately. Synthetic tests set
                // the effective scalar explicitly; this is not Google calc.
                if(!('formulaValue' in v))columnGrid[r][c]=v.stringValue??v.numberValue??v.boolValue??'';
              }
            }
          } else if(request.updateDimensionProperties) {
            const u=request.updateDimensionProperties,r=u.range,metadata=r.dimension==='ROWS'?columnRowMetadata:columnColumnMetadata;
            if(r.sheetId!==sheetId('確認'))throw Error('foreign dimension');
            for(let i=r.startIndex??0;i<r.endIndex;i++)metadata[i]=patchCellMasked(metadata[i] || {},u.properties,u.fields);
          } else if(request.updateSheetProperties) {
            columnGridProperties={...columnGridProperties,...request.updateSheetProperties.properties.gridProperties};
          } else if(request.addDimensionGroup) {
            addSiblingGroup(columnRowGroups,request.addDimensionGroup.range);
          } else if(request.updateDimensionGroup) {
            const g=request.updateDimensionGroup.dimensionGroup,target=groupAt(columnRowGroups,g);
            if(!target)throw Error('missing row group');target.collapsed=g.collapsed;
            for(let i=g.range.startIndex;i<g.range.endIndex;i++)columnRowMetadata[i]={...columnRowMetadata[i],hiddenByUser:g.collapsed};
          } else if(request.updateBorders) {
            const u=request.updateBorders,r=u.range;
            if(r.sheetId!==sheetId('確認'))throw Error('foreign borders');
            for(let col=r.startColumnIndex??0;col<r.endColumnIndex;col++)for(const [side,row] of [['top',r.startRowIndex],['bottom',r.endRowIndex-1]])if(u[side]) {
              const key=(row+1)+':'+(col+1),cell=columnCells[key]??={};cell.userEnteredFormat??={};cell.userEnteredFormat.borders??={};cell.userEnteredFormat.borders[side]=clone(u[side]);
            }
          } else if(!['setDataValidation'].some(k=>request[k]))
            throw Error('unexpected column request');
        }
        if(input.fault==='after')throw Error('lost after write');
        return {getResponseCode:()=>200};
      }
      if(batch.requests.some(r=>r.appendDimension)) {
        writes++;
        if(input.fault==='before')throw Error('lost before write');
        for(const r of batch.requests) {
          if(r.appendDimension){
            if(r.appendDimension.sheetId!==sheetId('確認') || r.appendDimension.dimension!=='COLUMNS' || r.appendDimension.length!==14)
              throw Error('unexpected dimension update');
            currentUiWidth+=14;
          } else if(r.updateCells) {
            const u=r.updateCells;
            if(u.range.sheetId!==sheetId('確認') || u.range.startColumnIndex!==98 || u.range.endColumnIndex!==112)throw Error('unexpected upgrade range');
            const values=u.rows[0].values.map(v=>v.userEnteredValue.stringValue);
            const row=u.range.startRowIndex===0?uiHeaders:ui[u.range.startRowIndex-1];
            row.splice(98,14,...values);
          } else if(!r.updateDimensionProperties)throw Error('unexpected upgrade request');
        }
        if(input.upgrade_owner_race && ui.length)ui[0][7]='Competing owner input';
        if(input.upgrade_property_race)properties.UNRELATED='competing change';
        if(input.fault==='after')throw Error('lost after write');
        return {getResponseCode:()=>200};
      }
      put(batch.requests.map(({updateCells:u})=>({tab:sheetName(u.range.sheetId),row:u.range.startRowIndex+1,column:u.range.startColumnIndex,
        values:u.rows[0].values.map(x=>{
          const v=x.userEnteredValue;
          if('formulaValue' in v)throw Error('unapproved formula injection');
          return v.stringValue??v.numberValue??v.boolValue;
        })})));
      return {getResponseCode:()=>200};
    }
    if(columnGrid && url==='https://sheets.googleapis.com/v4/spreadsheets/'+config.spreadsheet_id+'/values:batchUpdateByDataFilter') {
      writes++;if(input.fault==='before')throw Error('lost before write');
      const body=JSON.parse(options.payload);let totalUpdatedCells=0;
      if(input.column_move==='before_formula' && body.valueInputOption==='USER_ENTERED')moveColumnFixture();
      if(!['RAW','USER_ENTERED'].includes(body.valueInputOption))throw Error('unexpected value interpretation');
      for(const update of body.data) {
        const matches=columnMetadata.filter(d=>d.metadataId===update.dataFilter.developerMetadataLookup.metadataId);
        if(matches.length!==1)throw Error('missing column metadata');
        const col=matches[0].location.dimensionRange.startIndex;
        update.values.forEach((row,r)=>{if(row[0]!==null){
          const key=(r+1)+':'+(col+1);
          if(body.valueInputOption==='USER_ENTERED') {
            if(typeof row[0]!=='string' || !row[0].startsWith('='))throw Error('non-generated formula');
            columnCells[key]={...columnCells[key],userEnteredValue:{formulaValue:row[0]}};
          } else {columnGrid[r][col]=row[0];columnCells[key]={...columnCells[key],userEnteredValue:typeof row[0]==='boolean'?{boolValue:row[0]}:typeof row[0]==='number'?{numberValue:row[0]}:{stringValue:row[0]}};}
          totalUpdatedCells++;
        }});
      }
      if(input.fault==='after')throw Error('lost after write');
      return {getResponseCode:()=>200,getContentText:()=>JSON.stringify({spreadsheetId:config.spreadsheet_id,totalUpdatedCells})};
    }
    gateGets++;
    if(url!=='https://api.github.com/repos/'+config.repository+'/actions/variables/RECEIPT_VALIDATION_ENABLED' || options.method!=='get')throw Error('forbidden IO');
    if(input.fault==='gate')throw Error('private token');
    return {getResponseCode:()=>input.gate_status??200,getContentText:()=>JSON.stringify({name:'RECEIPT_VALIDATION_ENABLED',value:input.gate??'true'})};
  }}});
for(const name of ['Columns.gs','Code.gs','Sheets.gs','Purposes.gs','Review.gs','ReviewSetup.gs','TaxCorrection.gs','PolicyRecheck.gs','Hosted.gs','ColumnPorts.gs','ColumnCutover.gs'])vm.runInContext(fs.readFileSync('apps-script/receipt-validation/'+name,'utf8'),ctx);
if(input.capacity_fail_before_decoration) {
  const real=ctx.receiptColumnDecorate_;
  ctx.receiptColumnDecorate_=(...args)=>{
    if(args[5]?.capacityOnly===true)throw Error('Synthetic interruption after initial structure');
    return real(...args);
  };
}
if(input.capacity_derived_fail_after_batch) {
  const real=ctx.receiptReviewSendRequests_;let sent=0;
  ctx.receiptReviewSendRequests_=(requests,...args)=>{
    const result=real(requests,...args);
    if(requests.some(r=>r.repeatCell?.fields==='userEnteredFormat.backgroundColor,dataValidation') && ++sent===input.capacity_derived_fail_after_batch)
      throw Error('Synthetic lost derived batch response');
    return result;
  };
}
if(input.capacity_derived_step_lost_response || input.capacity_derived_step_fail_before_write || input.capacity_derived_lifecycle_lost) {
  const real=ctx.receiptCapacityDerivedStep_;
  ctx.receiptCapacityDerivedStep_=(command,...args)=>{
    if(input.capacity_derived_step_fail_before_write && command.action==='capacity_apply_derived_step')throw Error('Synthetic before derived step delivery');
    const result=real(command,...args);
    if(input.capacity_derived_step_lost_response && command.action==='capacity_apply_derived_step')throw Error('Synthetic lost derived step response');
    return result;
  };
  if(input.capacity_derived_lifecycle_lost) {
    const invoke=ctx.receiptCapacityCommand_;
    ctx.receiptCapacityCommand_=(command,...args)=>{
      const result=invoke(command,...args);
      if(command.action===input.capacity_derived_lifecycle_lost)throw Error('Synthetic lost derived lifecycle reply');
      return result;
    };
  }
}
if(input.legacy_spreadsheet_reader) {
  // The PR205 reader, over the real REST writer and real command/comparison.
  const real=ctx.receiptReviewPorts_;
  ctx.receiptReviewPorts_=c=>{
    const p=real(c),read=(name,width)=>{
      const s=sheet(name);return s.getRange(1,1,Math.max(1,s.getLastRow()),width).getValues();
    };
    return {...p,readCases:()=>read('_receipt_cases',7),readRequests:()=>read('_receipt_requests',10),readUI:()=>read('確認',98).slice(1)};
  };
}
const ports={uiWidth,readCases:()=>clone(cases),readTax:()=>clone(tax),readTaxIfPresent:()=>clone(tax),readPolicy:()=>clone(policy),readRequests:()=>{
  if(writes && input.fault==='readback')throw Error('private');return clone(requests);
},readUI:()=>{
  captures++;
  const result=clone(ui);
  if(input.fault==='capture' && captures%2===0 && result.length)result[0][7]='competing edit';
  return result;
},decorate:()=>{decorations++;},write:put};
if(!input.http_ports)ctx.receiptReviewPorts_=()=>ports;
const errors=[],outputs=[];
for(const command of input.commands || []) {
  try {
    if(command.action==='storage_decode')outputs.push(ctx.receiptStorageDecodeRoot_(command.text??JSON.stringify(command.root)));
    else if(command.action==='hosted')outputs.push(ctx.receiptHostedBackend(command.command));
    else if(command.action==='identity_record')outputs.push(ctx.receiptIdentityRecord_(command.root,command.source));
    else if(command.action==='identity_verify') {
      let i=0;outputs.push(ctx.receiptIdentityVerify_(command.record,()=>command.metadata[i++]));
    }
    else if(command.action==='bootstrap')outputs.push(ctx.receiptHostedBootstrap(command.command));
    else if(command.action==='validation_reconcile')outputs.push(ctx.receiptHostedReconcileValidation(command.command));
    else if(command.action==='manual_post')outputs.push(ctx.receiptHostedPostValidated(command.command));
    else if(command.action==='manual_formulas')outputs.push([...ctx.receiptHostedManualTotalFormulas_(),ctx.receiptHostedDraftResultFormula_(command.entry)]);
    else if(command.action==='draft_reconcile')outputs.push(ctx.receiptHostedReconcileDrafts(command.command));
    else if(command.action==='hosted_start')outputs.push(ctx.receiptHostedStart());
    else if(command.action==='register') {
      const range={getSheet:()=>({getName:()=> '確認',getParent:()=>({getId:()=>config.spreadsheet_id})}),
        getRow:()=>columnGrid?11:2,getColumn:()=>columnGrid?(command.case_column || 2):9,getNumRows:()=>command.num_rows || 1,getNumColumns:()=>command.num_columns || 1};
      outputs.push(ctx.receiptReviewEdited({range,source:{getId:()=>input.event_book || config.spreadsheet_id},
        triggerUid:input.event_trigger || 'synthetic-trigger',
        user:input.editor_missing?undefined:{getEmail:()=>input.editor_override || config.owner_email},
        value:'register:'+command.request_id,oldValue:'ready:'+command.request_id}));
    } else if(command.action==='source_binding_install')outputs.push(ctx.receiptHostedInstallSourceBindings(command.command));
    else if(command.action==='start')outputs.push(ctx.receiptReviewStart());
    else if(command.action==='registration_enable')outputs.push(ctx.receiptReviewRegistrationEnable());
    else if(command.action==='registration_disable')outputs.push(ctx.receiptReviewRegistrationDisable());
    else if(command.action==='registration_status')outputs.push(ctx.receiptReviewRegistrationStatus(command.request_id,
      command.verify_source));
    else if(command.action==='normal_scope_status')outputs.push(ctx.receiptHostedNormalScopeStatus());
    else if(command.action==='normal_scope')outputs.push(ctx.receiptHostedNormalScope(command.command));
    else if(command.action==='tax_setup')outputs.push(ctx.receiptReviewPrepareTaxCorrections());
    else if(command.action==='policy_setup')outputs.push(ctx.receiptReviewPreparePolicyRecheck());
    else if(command.action==='stop')outputs.push(ctx.receiptReviewStop());
    else if(command.action==='snapshot')outputs.push(ctx.receiptReviewSnapshot_(command.row,command.entry));
    else if(command.action==='column_to')outputs.push(ctx.receiptColumnTo_(command.row,command.entry));
    else if(command.action==='column_from')outputs.push(ctx.receiptColumnFrom_(command.column,command.entry));
    else if(command.action==='column_expand')outputs.push(ctx.receiptColumnExpand_(command.row,command.entry));
    else if(command.action==='column_manifest')outputs.push(vm.runInContext('REVIEW_COLUMN_LAYOUT',ctx));
    else if(command.action==='column_formulas')outputs.push([...ctx.receiptColumnTotals_(command.entry),ctx.receiptColumnResult_(command.entry,false,true)]);
    else if(command.action==='column_styles')outputs.push(ctx.receiptColumnStyleRequests_(1,command.columns || 3));
    else if(command.action==='column_links')outputs.push(ctx.receiptColumnLinkRequests_(1,command.target));
    else if(command.action==='column_controls')outputs.push(ctx.receiptColumnVerifyControls_(ctx.SpreadsheetApp.openById(config.spreadsheet_id),ctx.receiptReviewPorts_(ctx.receiptReviewConfig_())));
    else if(command.action==='column_warning')outputs.push(ctx.receiptColumnUpdateWarning_(ctx.SpreadsheetApp.openById(config.spreadsheet_id),ctx.receiptReviewPorts_(ctx.receiptReviewConfig_())));
    else if(command.action==='review_batch')outputs.push(ctx.receiptReviewSendRequests_(command.requests,ctx.receiptReviewConfig_()));
    else if(command.action==='column_groups')outputs.push(ctx.receiptColumnGroups_(1,command.rows || [],!!command.create));
    else if(command.action==='column_cutover_target')outputs.push(ctx.receiptColumnCutoverTarget_(command.archive,JSON.parse(command.archive.source_json)));
    else if(command.action==='column_property_get_count')outputs.push(propertyGets);
    else if(command.action==='capacity_initial_requests')outputs.push(ctx.receiptCapacityCompactInitial_(command.requests));
    else if(command.action==='capacity_prepare')outputs.push(ctx.receiptCapacityPrepare_(command.before,command.entries));
    else if(command.action==='capacity_styles')outputs.push(ctx.receiptCapacityStyleRequests_(1,command.columns || 3));
    else if(command.action==='capacity_decoration_requests')outputs.push(ctx.receiptCapacityDecorationRequests_(command.requests));
    else if(command.action==='capacity_decoration_plan') {
      const plan=ctx.receiptCapacityPrepare_(command.before,command.entries),rows=Array.from({length:command.before.properties.gridProperties.columnCount-1},()=>[]);
      const shared={rows,registered:new Set((command.registered || [])),formulaData:[],capacityOnly:true,decorationRequests:[]};
      rows.columnBindings=new Map();rows.columnCells=new Map();
      for(const item of plan.cases) {
        rows[item.column-1]=item.expanded;rows.columnBindings.set(item.entry.case_id,item.column+100);
        for(let r=0;r<388;r++)rows.columnCells.set(r+':'+item.column,command.before.cells[r][item.column]);
      }
      const ss=ctx.SpreadsheetApp.openById(config.spreadsheet_id);
      for(const item of plan.cases)ctx.receiptColumnDecorate_(ss,0,item.entry,{},false,shared);
      const decoration=ctx.receiptCapacityDecorationRequests_(shared.decorationRequests,true),sid=command.before.properties.sheetId,
        groups=ctx.receiptColumnGroups_(sid,plan.cases.map(c=>c.expanded),true,vm.runInContext('REVIEW_COLUMN_LAYOUT',ctx))
          .filter(r=>(r.addDimensionGroup?.range || r.updateDimensionGroup?.dimensionGroup?.range)?.startIndex>=389),
        initial=[...plan.requests,...ctx.receiptCapacityStyleRequests_(sid,command.before.properties.gridProperties.columnCount),...groups];
      outputs.push({requests:decoration,formulaData:shared.formulaData,initialBytes:Buffer.byteLength(JSON.stringify({requests:initial})),
        initialRequestCount:initial.length,decorationApiBatches:ctx.receiptCapacityBatches_(decoration,'requests').length,
        formulaApiBatches:ctx.receiptCapacityBatches_(shared.formulaData,'formulas').length});
    }
    else if(command.action==='capacity_backup_decode')outputs.push(ctx.receiptCapacityBackupDecode_(command.bytes,command.reference));
    else if(command.action==='capacity_backup_summary') {
      const value=ctx.receiptCapacityBackupDecode_(command.bytes,command.reference);
      outputs.push({record:value.record,rows:value.source.properties.gridProperties.rowCount,columns:value.source.properties.gridProperties.columnCount,
        catalog_rows:value.catalog_rows.length,request_rows:value.request_rows.length});
    }
    else if(command.action==='hosted_trace')outputs.push(ctx.receiptHostedTrace_(command.trace_action,command.phase)??null);
    else if(command.action==='capacity_check_captured_inputs')outputs.push(ctx.receiptCapacityVerifyCapturedInputs_(command.before,command.plan));
    else if(command.action==='capacity_backup_load')outputs.push(ctx.receiptCapacityLoadBackup_(command.reference,ctx.receiptReviewConfig_()));
    else if(command.action==='capacity_archive_plan') {
      const plan=ctx.receiptCapacityArchivePlan_(command.archive,command.spreadsheet_id);
      outputs.push({requests:plan.requests,cases:plan.cases,cases_digest:ctx.receiptCapacityCasesDigest_(plan)});
    }
    else if(command.action==='capacity_batches')outputs.push(ctx.receiptCapacityBatches_(command.items,command.kind));
    else if(command.action==='capacity_derived_batch')outputs.push(ctx.receiptCapacityDerivedBatch_(command.requests));
    else if(command.action==='capacity_validation_owned')outputs.push(ctx.receiptColumnValidationOwned_(command.rule));
    else if(command.action==='capacity_validation_patch')outputs.push(ctx.receiptCapacityValidationPatch_(command.before,command.wanted));
    else if(command.action==='capacity_color_equal')outputs.push(ctx.receiptCapacityColorEqual_(command.actual,command.generated));
    else if(command.action==='capacity_derived_unpack')outputs.push(ctx.receiptCapacityDerivedUnpack_(command.value,command.values || null));
    else if(command.action==='capacity_derived_unpack_digest')outputs.push(ctx.receiptCapacitySnapshotDigest_(ctx.receiptCapacityDerivedUnpack_(command.value,command.values || null)));
    else if(command.action==='capacity_cell_runs')outputs.push(ctx.receiptColumnCellRuns_(command.cells,command.sheet_id));
    else if(command.action==='capacity_derived_model') {
      // Offline planner/model only: never fabricates a Root/authority response.
      const c=ctx.receiptReviewConfig_(),archive=ctx.receiptCapacityLoadBackup_(command.reference,c),plan=ctx.receiptCapacityArchivePlan_(archive,c.spreadsheet_id),
        ss=ctx.SpreadsheetApp.openById(c.spreadsheet_id),ports=ctx.receiptReviewPorts_(c),steps=[];
      let done=false;
      for(let i=0;i<64;i++) {
        // The large workload model can read current mock-port CellData
        // directly. Full RPC/freshness is tested separately by the lifecycle
        // tests; the model always finishes with an independent full capture.
        const fresh=input.model_reuse_capture?{before:{properties:{...input.column_sheet_properties,sheetId:sheetId('確認')},
          cells:Array.from({length:currentGridRows},(_,r)=>Array.from({length:uiWidth()},(_,col)=>columnCells[(r+1)+':'+(col+1)] || {})),
          sheet_metadata:{protectedRanges:clone(protections)}}}:ctx.receiptColumnGridBackup_(c,true);
        const proposal=ctx.receiptCapacityDerivedNext_(plan,fresh,archive,ss,ports);
        if(input.model_progress)process.stderr.write(JSON.stringify({step:i,kind:proposal.kind,cells:proposal.cells,bytes:Buffer.byteLength(JSON.stringify(proposal.payload))})+'\n');
        if(proposal.kind==='done'){done=true;break;}
        steps.push({kind:proposal.kind,cells:proposal.cells,bytes:Buffer.byteLength(JSON.stringify(proposal.payload)),
          ...(input.model_capture_proposals?{proposal}: {})});
        if(proposal.kind==='formulas')ctx.receiptColumnFilteredWrite_(c,proposal.payload,'USER_ENTERED');
        else ctx.receiptReviewSendRequests_(proposal.payload,c);
      }
      if(!done)throw Error('Synthetic derived model did not finish');
      outputs.push({model_only:true,steps});
    }
    else if(command.action==='pdf_draft_refresh_plan')outputs.push(ctx.receiptPDFDraftRefreshPlan_(command.value));
    else if(command.action==='pdf_draft_refresh_bundle')outputs.push(ctx.receiptPDFDraftRefreshBundle_(command.value));
    else if(command.action==='pdf_draft_refresh_observe')outputs.push(ctx.receiptPDFDraftRefreshObserve_(command.entry,
      ctx.receiptReviewPorts_(ctx.receiptReviewConfig_()),ctx.receiptReviewConfig_()));
    else if(command.action==='capacity_financial_status')outputs.push(ctx.receiptReviewCapacityFinancialStatus());
    else if(command.action==='capacity_snapshot_digest')outputs.push(ctx.receiptCapacitySnapshotDigest_(command.value));
    else if(command.action==='capacity_snapshot_reference') {
      const typed=v=>{
        if(v===null)return ['null'];if(typeof v==='boolean')return ['bool',v?'true':'false'];if(typeof v==='string')return ['string',v];
        if(typeof v==='number') {
          if(!Number.isFinite(v) || Number.isInteger(v) && !Number.isSafeInteger(v))throw Error('reference number');
          const b=new DataView(new ArrayBuffer(8));b.setFloat64(0,v,false);
          return ['number',Array.from({length:8},(_,i)=>b.getUint8(i).toString(16).padStart(2,'0')).join('')];
        }
        if(Array.isArray(v))return ['array',v.map(typed)];
        return ['object',Object.keys(v).sort().map(k=>[k,typed(v[k])])];
      };
      outputs.push(ctx.receiptSheetsHash_(ctx.receiptCanonical_(typed(command.value))));
    }
    else if(command.action==='capacity_cell_runs_reference') {
      const result=[],cells=command.cells;
      for(let col=0;col<cells[0].length;col++) {
        let start=0,prior=ctx.receiptColumnEntered_(cells[0][col]);
        for(let row=1;row<=cells.length;row++) {
          const current=row<cells.length?ctx.receiptColumnEntered_(cells[row][col]):null;
          if(ctx.receiptCanonical_(current)!==ctx.receiptCanonical_(prior)) {
            result.push({repeatCell:{range:{sheetId:command.sheet_id,startRowIndex:start,endRowIndex:row,startColumnIndex:col,endColumnIndex:col+1},
              cell:prior,fields:'userEnteredValue,userEnteredFormat,dataValidation,note,textFormatRuns,chipRuns'}});
            start=row;prior=current;
          }
        }
      }
      outputs.push(result);
    }
    else if(command.action==='capacity_source_digest')outputs.push(ctx.receiptCapacitySourceDigest_(command.value));
    else if(command.action==='column_archive_unpack')outputs.push(ctx.receiptColumnArchiveUnpack_(command.packed));
    else if(command.action==='column_cutover_backup')outputs.push(ctx.receiptColumnLegacyBackup_(ctx.receiptReviewConfig_()));
    else if(command.action==='capacity_grid_backup')outputs.push(ctx.receiptColumnGridBackup_(ctx.receiptReviewConfig_(),true));
    else if(command.action==='column_cutover')outputs.push(ctx.receiptHostedColumnCutover(command.command));
    else if(command.action==='column_cutover_raw') {
      const query=new URLSearchParams({ranges:command.range,fields:command.fields || 'spreadsheetId,sheets(properties)'});
      const reply=ctx.UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+config.spreadsheet_id+'?'+query,
        {method:'get',followRedirects:false});outputs.push(JSON.parse(reply.getContentText()));
    }
    else if(command.action==='formulas')outputs.push(ctx.receiptReviewFormulas_(!!command.tax,!!command.policy));
    else if(command.action==='layout')outputs.push(ctx.receiptReviewHideConfirmationColumns_(sheet('確認')));
    else if(command.action==='purpose_formula')outputs.push(ctx.purposeReviewResultFormula_(command.entry));
    else if(command.action==='purpose_upgrade_plan')outputs.push(ctx.purposeReviewUpgradePlan_(ui,ctx.receiptReviewCatalog_(ports).entries));
    else if(command.action==='purpose_upgrade_requests')outputs.push(ctx.purposeReviewUpgradeRequests_(command.plan,command.sheet_id));
    else if(command.action==='purpose_upgrade_verify')outputs.push(ctx.purposeReviewVerifyUpgrade_(command.before,command.after));
    else if(command.action==='purpose_upgrade_apply')outputs.push(ctx.receiptReviewUpgradeUnified());
    else outputs.push(ctx.receiptReviewBackend(command));
  } catch(error){errors.push(error.message);outputs.push(null);}
}
process.stdout.write(JSON.stringify({cases,requests,ui,protections,ui_width:uiWidth(),column_grid:columnGrid??undefined,column_cells:columnGrid?columnCells:undefined,column_metadata:columnGrid?columnMetadata:undefined,
  column_row_metadata:columnGrid?columnRowMetadata:undefined,column_column_metadata:columnGrid?columnColumnMetadata:undefined,column_grid_properties:columnGrid?columnGridProperties:undefined,column_row_groups:columnGrid?columnRowGroups:undefined,
  tax,policy,tax_exists:taxExists,policy_exists:policyExists,outputs,errors,writes,gateGets,driveGets,decorations,properties,formulas,batches,validationCount,
  hiddenColumns,clearedValidations,notes,checkboxes,diagnostics,traces,restGets,spreadsheetReads,gridReads,gridResponseSizes,sleeps,formula_cells:formulaCells??undefined}));
