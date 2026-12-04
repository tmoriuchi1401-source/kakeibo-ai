const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const script=readFileSync(__dirname+'/Code.gs','utf8');
const id='12345678-1234-1234-1234-123456789abc';
const owner='owner@example.test';
const wife='wife@example.test';
function harness({enabled=true,actor=owner,expired=false}={}) {
  const queue=[['request_id','state','payload_json','submitted_at','expense_id','message']];
  const cats=[['その他','未分類'],['食費','外食']];
  const calls=[];
  const props={MANUAL_OWNER_EMAIL:owner,MANUAL_SPREADSHEET_ID:'sheet',MANUAL_CLOUD_QUEUE_ENABLED:enabled?'true':'false',
    MANUAL_IDENTITY_AUDIENCE:'synthetic-audience',MANUAL_HOUSEHOLD_EMAILS:JSON.stringify([owner,wife])};
  const queueSheet={
    appendRow:r=>queue.push(r),getLastRow:()=>queue.length,
    getRange:(row,col)=>({
      createTextFinder:needle=>({matchEntireCell(){return this},findNext:()=>{
        const index=queue.findIndex((r,i)=>i>0&&r[0]===needle);
        return index<0?null:{getRow:()=>index+1};
      }}),
      getValues:()=>[queue[row-1].slice(col-1,col+5)],
      setValue:()=>{throw Error('unexpected status update')},
    })};
  const catSheet={getRange:()=>({getDisplayValues:()=>cats})};
  const ss={getSheetByName:name=>({'_手入力受付':queueSheet,'カテゴリ':catSheet,'支出明細':{}})[name]};
  const ctx=vm.createContext({
    SpreadsheetApp:{openById:()=>ss,flush:()=>{}},
    Session:{getActiveUser:()=>({getEmail:()=>actor}),getEffectiveUser:()=>({getEmail:()=>owner})},
    PropertiesService:{getScriptProperties:()=>({getProperty:key=>props[key]})},
    LockService:{getScriptLock:()=>({waitLock:()=>{},releaseLock:()=>{}})},
    UrlFetchApp:{fetch:(url,options)=>{calls.push({url,options});
      assert.ok(url.startsWith('https://oauth2.googleapis.com/tokeninfo?id_token='));
      return {getResponseCode:()=>200,getContentText:()=>JSON.stringify({aud:props.MANUAL_IDENTITY_AUDIENCE,
        iss:'https://accounts.google.com',sub:'123456789',exp:Math.floor(Date.now()/1000)+(expired?-1:300),
        iat:Math.floor(Date.now()/1000),email_verified:true,email:actor})};}},
    ContentService:{MimeType:{JSON:'application/json'},createTextOutput:text=>({text,setMimeType(){return this}})},
    Utilities:{getUuid:()=>id,formatDate:()=> '2026-09-24'},Date,JSON,Number,String,Set,
  });
  vm.runInContext(script,ctx);
  const input={id,amount:'500',date:'2026-09-24',merchant:'お祭り',major:'食費',minor:'外食',note:''};
  const request=fields=>JSON.parse(ctx.doPost({postData:{type:'application/json',contents:JSON.stringify({
    identityToken:'synthetic-google-identity-token',...fields})}}).text);
  return {ctx,input,calls,queue,props,request};
}
test('capture private content once without a GitHub token or dispatch',()=>{
  const h=harness();
  assert.equal(h.ctx.manualSubmit(h.input).state,'queued');
  assert.equal(h.queue.length,2);
  assert.equal(JSON.parse(h.queue[1][2]).merchant,'お祭り');
  assert.equal(h.calls.length,0);
  assert.ok(!script.includes('MANUAL_GITHUB_TOKEN'));
  assert.ok(!script.includes('api.github.com'));
  h.ctx.manualSubmit(h.input);
  assert.equal(h.queue.length,2);
  assert.equal(h.calls.length,0);
});
test('category pair must exist in master; no dispatch on invalid selection',()=>{
  const h=harness();
  assert.throws(()=>h.ctx.manualSubmit({...h.input,minor:'未分類'}),/カテゴリ/);
  assert.equal(h.queue.length,1);
  assert.equal(h.calls.length,0);
});

test('wife uses existing verified Google identity for entry and cancellation',()=>{
  const h=harness({actor:wife}), cancel='12345678-1234-1234-1234-123456789abd';
  assert.throws(()=>h.ctx.manualSubmit(h.input),/管理者/);
  assert.equal(h.request({action:'submit',input:h.input}).result.state,'queued');
  assert.equal(JSON.parse(h.queue[1][2]).entered_by,wife);
  assert.equal(h.request({action:'cancel',targetId:id,cancelId:cancel}).result.state,'queued');
  assert.equal(JSON.parse(h.queue[2][2]).target,id);
  h.request({action:'cancel',targetId:id,cancelId:cancel});assert.equal(h.queue.length,3);
  assert.ok(!JSON.stringify(h.queue).includes('synthetic-google-identity-token'));
});
test('six-hour queue waiting does not extend the identity token acceptance window',()=>{
  const h=harness({actor:wife,expired:true});
  assert.equal(h.request({action:'submit',input:h.input}).ok,false);
  assert.equal(h.queue.length,1);
});
test('disabled reception rejects new input before append while retaining status',()=>{
  const h=harness({enabled:false});assert.equal(h.ctx.manualBootstrap().intakeEnabled,false);
  assert.throws(()=>h.ctx.manualSubmit(h.input),/一時停止/);assert.equal(h.queue.length,1);
  h.props.MANUAL_CLOUD_QUEUE_ENABLED='true';h.ctx.manualSubmit(h.input);
  h.props.MANUAL_CLOUD_QUEUE_ENABLED='false';assert.equal(h.ctx.manualSubmit(h.input).state,'queued');
  assert.equal(h.ctx.manualStatus(id).state,'queued');assert.equal(h.queue.length,2);
});
test('a new cancellation cannot adopt a historical uncertain attempt',()=>{
  const h=harness(),cancel='12345678-1234-1234-1234-123456789abd';
  h.ctx.manualSubmit(h.input);h.queue[1][1]='dispatching';
  assert.throws(()=>h.ctx.manualCancel(id,cancel),/照合/);
  assert.equal(h.queue.length,2);assert.equal(h.queue[1][1],'dispatching');
});
test('unlisted actor cannot enqueue; failure output contains no identity credential',()=>{
  const h=harness({actor:'other@example.test'});
  const result=h.request({action:'submit',input:h.input});assert.equal(result.ok,false);
  assert.ok(!JSON.stringify(result).includes('synthetic-google-identity-token'));assert.equal(h.queue.length,1);
});
test('existing family frontend uses Google identity and never retries an unknown delivery',()=>{
  const identity=readFileSync(__dirname+'/../manual-identity/Code.gs','utf8'),calls=[];
  const ctx=vm.createContext({Session:{getEffectiveUser:()=>({getEmail:()=>wife})},
    PropertiesService:{getScriptProperties:()=>({getProperty:key=>({MANUAL_OWNER_EMAIL:owner,MANUAL_HOUSEHOLD_EMAILS:JSON.stringify([owner,wife]),
      MANUAL_BACKEND_URL:'https://script.google.com/macros/s/synthetic/exec'})[key]})},
    ScriptApp:{getIdentityToken:()=> 'synthetic-google-identity-token'},
    UrlFetchApp:{fetch:(url,options)=>{calls.push({url,options});throw Error('synthetic response lost');}},JSON});
  vm.runInContext(identity,ctx);
  assert.throws(()=>ctx.manualSubmit({id}),/再送せず/);assert.equal(calls.length,1);
  assert.equal(JSON.parse(calls[0].options.payload).identityToken,'synthetic-google-identity-token');
});

function clientHarness({bootstrapError=false,intakeEnabled=true}={}) {
  const html=readFileSync(__dirname+'/Index.html','utf8');
  const fields=['amount','merchant','date','major','minor','note','save','undo','notice'];
  const elements=Object.fromEntries(fields.map(name=>[name,{value:'',disabled:false,hidden:false,
    replaceChildren(...options){this.options=options}}]));
  elements.save.disabled=true;elements.undo.hidden=true;
  const notices=[],calls=[],timers=[],states=new Map();
  Object.defineProperty(elements.notice,'textContent',{get:()=>notices.at(-1)||'',set:value=>notices.push(value)});
  const cancel='12345678-1234-1234-1234-123456789abd';
  const script={};
  Object.defineProperty(script,'run',{get(){
    let success,failure;
    return {withSuccessHandler(fn){success=fn;return this},withFailureHandler(fn){failure=fn;return this},
      manualBootstrap(){calls.push(['bootstrap']);if(bootstrapError){failure({message:'synthetic authentication unavailable'});return}
        success({today:'2026-12-04',categories:[['その他','未分類']],id,cancelId:cancel,intakeEnabled})},
      manualSubmit(input){calls.push(['submit',input]);success({id:input.id,state:'queued'})},
      manualCancel(targetId,cancelId){calls.push(['cancel',targetId,cancelId]);success({id:cancelId,state:'queued'})},
      manualStatus(requestId){calls.push(['status',requestId]);success({state:states.get(requestId)||'queued'})}};
  }});
  const context=vm.createContext({document:{getElementById:name=>elements[name]},google:{script},
    Option:function(text,value){this.text=text;this.value=value},Set,
    setTimeout:(fn,delay)=>{timers.push({fn,delay});}});
  vm.runInContext(html.match(/<script>([\s\S]*?)<\/script>/)[1],context);
  return {elements,notices,calls,timers,states,cancel};
}

test('the same family screen distinguishes accepted, waiting, running and completed',()=>{
  const h=clientHarness();h.elements.amount.value='500';h.elements.save.onclick();
  assert.ok(h.notices.includes('受付中…'));
  assert.match(h.elements.notice.textContent,/受付済み・処理待ち/);
  assert.equal(h.timers[0].delay,60000);
  assert.equal(h.notices.some(n=>n.includes('処理完了')),false);
  h.states.set(id,'running');h.timers.shift().fn();
  assert.match(h.elements.notice.textContent,/受付済み・処理中/);
  assert.equal(h.timers[0].delay,5000);
  h.states.set(id,'complete');h.timers.shift().fn();
  assert.match(h.elements.notice.textContent,/処理完了.*登録しました/);
  assert.equal(h.calls.filter(c=>c[0]==='submit').length,1);
});

test('waiting cancellation preserves IDs and ignores a late original-status response',()=>{
  const h=clientHarness();h.elements.amount.value='500';h.elements.save.onclick();h.elements.undo.onclick();
  assert.match(h.elements.notice.textContent,/取消受付済み・処理待ち/);
  h.states.set(id,'cancelled');h.timers.shift().fn();
  assert.match(h.elements.notice.textContent,/取消受付済み・処理待ち/);
  h.states.set(h.cancel,'complete');h.timers.shift().fn();
  assert.match(h.elements.notice.textContent,/処理完了.*取り消しました/);
  assert.deepEqual(h.calls.find(c=>c[0]==='cancel'),['cancel',id,h.cancel]);
  assert.equal(h.calls.filter(c=>c[0]==='submit').length,1);
});

test('bootstrap failure and maintenance keep registration disabled and retain input',()=>{
  for(const config of [{bootstrapError:true},{intakeEnabled:false}]){
    const h=clientHarness(config);h.elements.amount.value='500';
    assert.equal(h.elements.save.disabled,true);
    h.elements.save.onclick();
    assert.equal(h.calls.some(c=>c[0]==='submit'),false);
    assert.equal(h.elements.amount.value,'500');
  }
});

test('both existing HTML copies show the approved four JST times',()=>{
  const html=readFileSync(__dirname+'/Index.html','utf8');
  assert.equal(html,readFileSync(__dirname+'/../manual-identity/Index.html','utf8'));
  assert.ok(html.includes('00:12・06:12・12:12・18:12（日本時間）'));
});
