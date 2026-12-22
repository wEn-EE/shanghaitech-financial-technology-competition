// Local acceptance test. Start a fresh instance before each run.
const http = require('node:http');
const {performance} = require('node:perf_hooks');
const port = Number(process.argv[2] || 8000);
const count = 110;
const clients = Array.from({length:count}, () => ({
  agent:new http.Agent({keepAlive:true, maxSockets:1}), cookie:''
}));
const stages = {};
function call(client, path, method='GET') {
  const start = performance.now();
  return new Promise((resolve,reject)=>{
    const req = http.request({host:'127.0.0.1',port,path,method,agent:client.agent,
      headers:{Cookie:client.cookie,'Accept-Encoding':'identity'}}, res=>{
      let body='';
      res.on('data', chunk=>body+=chunk);
      res.on('end', ()=>{
        const ms=performance.now()-start;
        if(res.headers['set-cookie'])client.cookie=res.headers['set-cookie'][0].split(';')[0];
        if(res.statusCode===200 && path.startsWith('/api/context/linkage')){
          const data=JSON.parse(body);
          if(!data.recent || data.rows.length!==2*data.window) return reject(Error('bad window'));
        }
        resolve({status:res.statusCode, ms});
      });
    });
    req.setTimeout(15000,()=>req.destroy(Error('timeout')));
    req.on('error',reject);req.end();
  });
}
async function stage(name, paths, gap=0) {
  const rows=await Promise.all(clients.map(async(c,i)=>{
    if(gap)await new Promise(r=>setTimeout(r,i*gap));
    return call(c,paths[i%paths.length],name==='guest'?'POST':'GET');
  }));
  const ok=rows.filter(r=>r.status===200).map(r=>r.ms).sort((a,b)=>a-b);
  const codes={};
  for(const r of rows)codes[r.status]=(codes[r.status]||0)+1;
  stages[name]={codes,p95_ms:ok.length?+ok[Math.ceil(ok.length*.95)-1].toFixed(2):null};
  return ok.length===count;
}
async function run(){
  // Warm TCP connections separately. Logins still use the regular IP quota.
  await stage('html',['/']);
  if(!await stage('guest',['/api/guest']))return;
  const url='/api/context/linkage?as_of=2025-04-08T06:00:00';
  const paths=['/api/calendar','/api/assets','/api/state?as_of=2025-04-08',
    '/api/evidence?as_of=2025-04-08T06:00:00&limit=3',url,url+'&window=60'];
  for(const [i,path] of paths.entries())await stage('wave_'+i,[path]);
  for(let i=0;i<3;i++)await stage('burst_'+i,paths);
  for(let i=0;i<3;i++)await stage('paced_'+i,paths,5);
}
run().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>{
  clients.forEach(c=>c.agent.destroy());
  console.log(JSON.stringify({count,stages},null,2));
});
