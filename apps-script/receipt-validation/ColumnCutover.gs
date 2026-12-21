/** Separately approved OFF UI cutover. Existing owner, ScriptLock and Drive archive. */
const REVIEW_COLUMN_CELL_FIELDS=['userEnteredValue','userEnteredFormat','dataValidation','note','textFormatRuns','chipRuns'];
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
function receiptColumnCellRuns_(cells,sheetId) {
  const out=[],mask=REVIEW_COLUMN_CELL_FIELDS.join(',');
  for(let col=0;col<cells[0].length;col++) {
    let start=0,prior=receiptColumnEntered_(cells[0][col]);
    for(let row=1;row<=cells.length;row++) {
      const current=row<cells.length?receiptColumnEntered_(cells[row][col]):null;
      if(receiptCanonical_(current)!==receiptCanonical_(prior)) {
        out.push({repeatCell:{range:{sheetId,startRowIndex:start,endRowIndex:row,startColumnIndex:col,endColumnIndex:col+1},cell:prior,fields:mask}});
        start=row;prior=current;
      }
    }
  }
  return out;
}
function receiptColumnLegacyBackup_(c) {
  const sheet=SpreadsheetApp.openById(c.spreadsheet_id).getSheetByName('確認');
  const fields='spreadsheetId,sheets(properties,protectedRanges,merges,charts,slicers,tables,conditionalFormats,bandedRanges,basicFilter,filterViews,developerMetadata,rowGroups,columnGroups,data(startRow,startColumn,rowData(values(userEnteredValue,userEnteredFormat,dataValidation,note,textFormatRuns,chipRuns,effectiveValue)),rowMetadata(pixelSize,hiddenByUser,developerMetadata),columnMetadata(pixelSize,hiddenByUser,developerMetadata)))';
  function get(range) {
    const response=UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/'+c.spreadsheet_id+'?ranges='+encodeURIComponent(range)+'&fields='+encodeURIComponent(fields),
      {method:'get',followRedirects:false,muteHttpExceptions:true,headers:{Authorization:'Bearer '+ScriptApp.getOAuthToken()}});
    if(response.getResponseCode()!==200)throw Error('column_cutover_read_unknown');
    const value=JSON.parse(response.getContentText());
    if(value.spreadsheetId!==c.spreadsheet_id || value.sheets?.length!==1 || value.sheets[0].properties?.sheetId!==sheet.getSheetId())throw Error('column_cutover_binding');
    return value.sheets[0];
  }
  const probe=get("'確認'!A1:A1"),p=probe.properties,g=p.gridProperties;
  if(p.title!=='確認' || g.columnCount!==112 || !Number.isInteger(g.rowCount) || g.rowCount<REVIEW_COLUMN_LAYOUT_V1.fields.length || g.rowCount>1000)
    throw Error('column_cutover_layout');
  const cells=Array.from({length:g.rowCount},()=>Array.from({length:g.columnCount},()=>({}))),
    rows=Array.from({length:g.rowCount},()=>({})),cols=Array.from({length:g.columnCount},()=>({}));
  const metadata=Object.fromEntries(Object.entries(probe).filter(([k])=>!['properties','data'].includes(k)));
  const step=Math.floor(49000/g.columnCount);
  for(let start=0;start<g.rowCount;start+=step) {
    const part=get("'確認'!A"+(start+1)+':DH'+Math.min(g.rowCount,start+step));
    if(receiptCanonical_(part.properties)!==receiptCanonical_(p) ||
       receiptCanonical_(Object.fromEntries(Object.entries(part).filter(([k])=>!['properties','data'].includes(k))))!==receiptCanonical_(metadata))
      throw Error('column_cutover_concurrent_edit');
    for(const block of part.data || []) {
      const sr=block.startRow || 0,sc=block.startColumn || 0;
      (block.rowData || []).forEach((row,i)=>(row.values || []).forEach((cell,j)=>{cells[sr+i][sc+j]=cell;}));
      (block.rowMetadata || []).forEach((v,i)=>{rows[sr+i]=v;});
      (block.columnMetadata || []).forEach((v,i)=>{cols[sc+i]=v;});
    }
  }
  return {source:{spreadsheet_id:c.spreadsheet_id,properties:p,sheet_metadata:metadata,row_metadata:rows,column_metadata:cols,
    cells:receiptColumnCellRuns_(cells,p.sheetId)},values:cells.map(row=>row.map(cell=>{
      const v=cell.effectiveValue || {},keys=Object.keys(v);
      if(!keys.length)return '';
      if(keys.length!==1 || !['stringValue','numberValue','boolValue'].includes(keys[0]))throw Error('column_cutover_cell_error');
      return v[keys[0]];
    }))};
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
