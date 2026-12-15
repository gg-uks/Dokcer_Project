// Kibana 이미지 안의 취약한 Node 모듈을 고친 버전으로 교체한다 (kibana.Dockerfile 이 빌드 때 실행)
// - 받은 tarball 은 npm 레지스트리의 integrity(sha512)로 확인
// - 교체한 모듈이 요구하는 의존성이 범위에 안 맞으면, 최상위는 그대로 두고 그 모듈 아래 node_modules 에 맞는 버전을 넣는다
// - rimraf 3 안의 glob 7: del 6 이 rimraf 를 glob:false 로만 불러 실행되지 않는 코드 → 삭제 (rimraf 는 최상위 glob 을 로드만 함)
// 확인(2026-12-15): Fleet(tar) · Canvas(archiver) · archiver-utils · piscina(glob) · @kbn/cli(del) 위치에서 실제 호출 시험 OK, Kibana available
const fs=require('fs'),path=require('path'),crypto=require('crypto'),{execFileSync}=require('child_process');
const K='/usr/share/kibana/node_modules';
const list=[['cross-spawn','7.1.1'],['ws','8.23.0'],['minimatch','11.0.10'],['dompurify','3.5.0'],
  ['protobufjs','7.6.6'],['baseline-browser-mapping','2.11.12'],['tar','8.0.2'],['glob','14.0.6'],['node-forge','1.4.4']];
const dropNested=new Set(['glob']);
const semver=require(K+'/semver');
const reg=async n=>(await fetch('https://registry.npmjs.org/'+n.replace('/','%2f'))).json();
async function put(name,ver,dst,keepNm){                       // name@ver 를 dst 폴더에 설치 (integrity 확인)
  const meta=(await reg(name)).versions[ver]; if(!meta) throw new Error('없는 버전 '+name+'@'+ver);
  const buf=Buffer.from(await (await fetch(meta.dist.tarball)).arrayBuffer());
  const [alg,want]=meta.dist.integrity.split('-');
  if(crypto.createHash(alg).update(buf).digest('base64')!==want) throw new Error('integrity 불일치 '+name);
  const tmp=fs.mkdtempSync('/tmp/npm-'); fs.writeFileSync(tmp+'/p.tgz',buf);
  execFileSync('tar',['xzf',tmp+'/p.tgz','-C',tmp]);
  if(keepNm&&fs.existsSync(dst+'/node_modules')) execFileSync('cp',['-a',dst+'/node_modules',tmp+'/package/']);
  fs.rmSync(dst,{recursive:true,force:true}); fs.mkdirSync(path.dirname(dst),{recursive:true});
  execFileSync('cp',['-a',tmp+'/package',dst]); fs.rmSync(tmp,{recursive:true});
}
function find(dep,dir){for(let d=dir;;d=path.dirname(d)){const p=path.join(d,'node_modules',dep,'package.json');
  if(fs.existsSync(p))return JSON.parse(fs.readFileSync(p)).version; if(d==='/')return 'MISSING';}}
(async()=>{
  for(const [n,v] of list){ await put(n,v,path.join(K,n),!dropNested.has(n)); console.log('swap',n,'->',v); }
  for(const p of ['glob','minimatch']) fs.rmSync(K+'/rimraf/node_modules/'+p,{recursive:true,force:true});
  console.log('rm rimraf/node_modules/{glob,minimatch}');
  // 교체한 패키지(와 새로 넣은 하위 패키지)의 의존성을 요구 범위에 맞춤 — 최상위는 건드리지 않고 그 패키지 아래에 넣음
  const queue=list.map(([n])=>path.join(K,n)); let bad=0;
  while(queue.length){ const dir=queue.shift(); const pj=JSON.parse(fs.readFileSync(dir+'/package.json'));
    for(const [d,r] of Object.entries(pj.dependencies||{})){ if(d.startsWith('@types/')) continue;
      const v=find(d,dir); if(v!=='MISSING'&&semver.satisfies(v,r)) continue;
      const best=semver.maxSatisfying(Object.keys((await reg(d)).versions),r);
      if(!best){bad++;console.log('해결 못 함',pj.name,'->',d,r);continue;}
      const dst=path.join(dir,'node_modules',d); await put(d,best,dst,false);
      console.log('add',pj.name,'->',d+'@'+best,'(기존',v+')'); queue.push(dst); } }
  console.log(bad?'의존성 미해결 '+bad+'건':'의존성 모두 OK (@types/* 제외)');
})().catch(e=>{console.error(e);process.exit(1)});
