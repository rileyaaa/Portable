'use strict';
// Optional future disposable Windows QA; not wired or run.
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

const fixture = {items:[{name:'Portable synthetic converter proof',
                         api_key:'portable-synthetic-not-a-real-key-0001',
                         base_url:'https://offline.example.invalid/v1'}]};
const verifiesConverted = result => result?.accounts?.length === 1 &&
  result.accounts[0].name === fixture.items[0].name &&
  result.accounts[0].credentials.api_key === fixture.items[0].api_key &&
  result.accounts[0].credentials.base_url === fixture.items[0].base_url;
const need = (ok, label) => { if (!ok) throw new Error(label); };
const validRunId = id => typeof id==='string' && id.length>=1 && id.length<=20 && !/[^0-9]/.test(id);
const norm = p => path.resolve(p).toLowerCase();
const ordinary = (p, root) => {
  if (root) need(norm(p).startsWith(norm(root)+path.sep) || norm(p) === norm(root),'path_boundary');
  for(let q=p;;q=path.dirname(q)){
    const s=fs.lstatSync(q);
    need(!s.isSymbolicLink() && (s.isDirectory() || (q===p && s.isFile() && s.nlink===1)),'path_type');
    need(norm(fs.realpathSync.native(q))===norm(q),'path_reparse');
    if(q===path.dirname(q)) break;
  }
  return p;
};
async function main(){
  if(process.platform!=='win32' || process.env.GITHUB_ACTIONS!=='true' ||
     process.env.RUNNER_ENVIRONMENT!=='github-hosted'){
    console.log('OFFLINE_CONVERTER_NOT_RUN_NON_DISPOSABLE_WINDOWS');
    return 2;
  }
  const runId=process.env.GITHUB_RUN_ID;
  need(process.argv.length===3 && validRunId(runId),'job_scope');
  const stage=path.join(fs.realpathSync.native(process.env.RUNNER_TEMP),'portable-175-qa-'+runId);
  const root=ordinary(path.resolve(process.argv[2]),stage);
  need(norm(root)===norm(path.join(stage,'Fresh \u4fbf\u643a Portable','Codex')),'exact_package');
  need(norm(process.execPath)===norm(ordinary(path.join(root,'tool','node','node.exe'),root)),'not_bundled_node');
  const chrome=ordinary(path.join(root,'b01','chrome.exe'),root);
  const playwright=ordinary(path.join(root,'tool','automation','playwright','node_modules','playwright','index.js'),root);
  const html=ordinary(path.join(root,'Version_History','AI account format conversion','index.html'),root);
  const {chromium}=require(playwright);
  const scratch=fs.mkdtempSync(path.join(ordinary(path.join(root,'tmp'),root),'qa-offline-converter-'));
  const env={};
  for(const key of ['SystemRoot','WINDIR','SystemDrive','ComSpec','PATHEXT','OS','PROCESSOR_ARCHITECTURE'])
    if(process.env[key]) env[key]=process.env[key];
  env.PATH=path.join(root,'tool','node')+';'+path.join(env.SystemRoot,'System32');
  for(const key of ['HOME','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','ALLUSERSPROFILE','TEMP','TMP','TMPDIR'])
    env[key]=scratch;
  const context=await chromium.launchPersistentContext(path.join(scratch,'browser-profile'),{
    executablePath:chrome,headless:true,offline:true,serviceWorkers:'block',acceptDownloads:true,
    downloadsPath:scratch,env,timeout:60000,chromiumSandbox:true,
    args:['--disable-background-networking','--disable-component-update','--no-first-run',
          '--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']
  });
  let webRequested=0,pageFailed=0;
  try {
    await context.route(/^https?:/i,route=>{webRequested++;return route.abort('blockedbyclient');});
    const page=context.pages()[0] || await context.newPage();
    page.on('pageerror',()=>{pageFailed++;});
    await page.goto(pathToFileURL(html).href,{waitUntil:'load',timeout:20000});
    await page.locator('#inputText').fill(JSON.stringify(fixture));
    await page.locator('#convertBtn').click();
    await page.locator('#formatSelect').selectOption('sub2api');
    const masked=await page.locator('#preview code').textContent();
    need(masked.includes(fixture.items[0].name) && !masked.includes(fixture.items[0].api_key),'masked_preview');
    const [download]=await Promise.all([page.waitForEvent('download',{timeout:12000}),page.locator('#downloadBtn').click()]);
    need(download.suggestedFilename()==='sub2api.json','download_name');
    const file=path.join(scratch,'converted-proof.json');
    await download.saveAs(file);
    const checked=ordinary(file,root);
    need(fs.statSync(checked).size<40000,'download_size');
    need(verifiesConverted(JSON.parse(fs.readFileSync(checked,'utf8'))),'download_contents');
    need(pageFailed===0 && webRequested===0,'page_network_or_script_failure');
  } finally {await context.close();}
  console.log('WINDOWS_PACKAGED_CHROMIUM_CONVERTER_FILE_ENTRY_AND_DOWNLOAD=PASS');
  return 0;
}
module.exports={fixture,verifiesConverted,validRunId};
if(require.main===module) main().then(code=>{process.exitCode=code;}).catch(e=>{
  const label=(e?.message||'').replace(/[^a-z_]/g,'');
  const safe=new Set(['job_scope','exact_package','not_bundled_node','path_boundary','path_type','path_reparse',
                      'masked_preview','download_name','download_size','download_contents','page_network_or_script_failure']);
  console.log('CONVERTER_PROBE_FAILED='+(safe.has(label)?label:'native_invocation'));
  process.exitCode=7;
});
