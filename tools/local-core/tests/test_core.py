import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid
from orangehouse import evidence, paths, release_audit, review, routing
BASE = Path(__file__).resolve().parents[1]
NOW = '2030-01-01T12:01:00+08:00'

def fixture(name):
    return json.loads((BASE/'examples'/name).read_text(encoding='utf-8'))

class Sandbox(unittest.TestCase):
    def setUp(self):
        parent = Path(os.environ.get('OH_TEST_ROOT', BASE/'_test-runtime'))
        self.root = parent.resolve()/uuid.uuid4().hex
        self.root.mkdir(parents=True)
    def put(self, name, text):
        p = self.root/name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
        return p

class EvidenceTests(Sandbox):
    def test_roundtrip_and_changed_bytes(self):
        self.put('result.json', '{"passed": true}')
        m = evidence.create(self.root, ['result.json'])
        self.assertTrue(evidence.verify(self.root, m)['ok'])
        self.put('result.json', '{"passed":false}')
        self.assertEqual(evidence.verify(self.root, m)['changes'], [{'path':'result.json','reason':'changed'}])
    def test_missing_evidence(self):
        m = {'schema':1,'files':[{'path':'missing.md','bytes':0,'sha256':'0'*64}]}
        self.assertEqual(evidence.verify(self.root, m)['changes'][0]['reason'], 'missing')
    def test_empty_and_duplicate_input(self):
        self.put('a','a')
        for names in ([],['a','a']):
            with self.assertRaises(ValueError): evidence.create(self.root,names)
    def test_manifest_duplicate_and_schema(self):
        self.put('a','a'); m=evidence.create(self.root,['a']); m['files'].append(m['files'][0])
        with self.assertRaises(ValueError): evidence.verify(self.root,m)
        with self.assertRaises(ValueError): evidence.verify(self.root,{'schema':2,'files':[]})
    def test_unsafe_manifest_path(self):
        m={'schema':1,'files':[{'path':'../outside','bytes':1,'sha256':'0'*64}]}
        with self.assertRaises(ValueError): evidence.verify(self.root,m)
    def test_boolean_size_rejected(self):
        self.put('a','a'); m=evidence.create(self.root,['a']);m['files'][0]['bytes']=True
        with self.assertRaises(ValueError): evidence.verify(self.root,m)
    def test_json_types_and_missing_field(self):
        self.put('r.json','{"passed":true,"checks":3}')
        self.assertTrue(evidence.check_result(self.root,'r.json','passed',True)['ok'])
        self.assertFalse(evidence.check_result(self.root,'r.json','passed',1)['ok'])
        self.assertFalse(evidence.check_result(self.root,'r.json','missing',None)['ok'])

class ScopeTests(Sandbox):
    def setUp(self):
        super().setUp();self.g=[{'path':'output','kind':'directory','read':True,'write':True}]
        self.p=[{'path':'output/private','kind':'directory'}]
    def test_allow_new_file_without_creating_it(self):
        self.assertTrue(paths.check(self.root,['output/a.md'],self.g,self.p,'write')['ok'])
        self.assertFalse((self.root/'output').exists())
    def test_protected_overrides_grant(self):
        self.assertFalse(paths.check(self.root,['output/private/a.md'],self.g,self.p,'write')['ok'])
    def test_protected_descendant_blocks_parent_write(self):
        self.assertFalse(paths.check(self.root,["output"],self.g,self.p,"write")["ok"])
    def test_prefix_collision(self):
        self.assertFalse(paths.check(self.root,['output-other/a.md'],self.g,[],'write')['ok'])
    def test_invalid_paths(self):
        for s in ('../outside','/outside','C:/outside','\\\\server\\share','a\\b','./a','a//b','a/../b','a/*','a\x00b'):
            with self.subTest(path=s), self.assertRaises(ValueError): paths.member(self.root,s,False)
    def test_symlink_inside_root_rejected(self):
        self.put('original','x')
        try: (self.root/'alias').symlink_to(self.root/'original')
        except (OSError,NotImplementedError): self.skipTest('symlinks unavailable')
        with self.assertRaises(ValueError): paths.member(self.root,'alias')
    def test_missing_read_rejected(self):
        with self.assertRaises(FileNotFoundError): paths.check(self.root,['output/missing'],self.g,[],'read')
    def test_invalid_action_and_scope_rule(self):
        with self.assertRaises(ValueError): paths.check(self.root,['output/a'],self.g,[],'execute')
        with self.assertRaises(ValueError): paths.check(self.root,['output/a'],[{'path':'output','kind':'pattern'}],[],'write')

class ReviewTests(unittest.TestCase):
    def setUp(self): self.c=fixture('review-config.json');self.s=fixture('review-state.json')
    def choose(self,worker='alpha',level=3):
        return review.choose(worker,self.c,self.s['quotas'],self.s['availability'],level,NOW)
    def test_cross_family(self):
        self.assertEqual(self.choose()['provider'],'beta');self.assertEqual(self.choose('beta')['provider'],'alpha')
        self.assertEqual(self.choose()['effort'],'high')
    def test_self_review_route_rejected(self):
        self.c['routes']['alpha']=['alpha']
        with self.assertRaises(ValueError): self.choose()
    def test_only_explicit_fallbacks(self):
        self.c['routes']['alpha']=['beta'];self.c['providers']['beta']['enabled']=False
        self.c['providers']['gamma']['enabled']=True
        self.assertEqual(self.choose()['status'],'controller')
    def test_quota_boundary(self):
        self.s['quotas']['beta']['remaining_percent']=9.9;self.assertEqual(self.choose()['status'],'controller')
        self.s['quotas']['beta']['remaining_percent']=10;self.assertEqual(self.choose()['effort'],'medium')
    def test_stale_quota_uses_floor(self):
        self.s['quotas']['beta']['updated_at']='2000-01-01T00:00:00+08:00'
        self.assertEqual(self.choose()['effort'],'medium');self.assertFalse(self.choose()['quota']['fresh'])
        self.assertEqual(self.choose(level=1)['effort'],'low')
    def test_invalid_and_future_quota(self):
        for n in (True,-1,101,float('nan'),float('inf'),'60'):
            self.s['quotas']['beta']['remaining_percent']=n;self.assertFalse(self.choose()['quota']['fresh'])
        self.s['quotas']['beta']={'updated_at':'2031-01-01T00:00:00+08:00','remaining_percent':99}
        self.assertFalse(self.choose()['quota']['fresh'])
    def test_missing_availability_is_not_idle(self):
        self.s['availability']={};self.assertEqual(self.choose()['status'],'controller')
    def test_busy_grace_and_fallback(self):
        self.c['providers']['gamma']['enabled']=True;self.s['availability']['beta']['busy_seconds']=300
        self.assertEqual(self.choose()['status'],'wait')
        self.s['availability']['beta']['busy_seconds']=301;self.assertEqual(self.choose()['provider'],'gamma')
    def test_expiry_and_unknown_worker(self):
        self.c['providers']['beta']['expires_at']=NOW;self.assertEqual(self.choose()['status'],'controller')
        self.assertEqual(self.choose('unrecorded')['status'],'controller')
    def test_timezone_level_and_busy_validation(self):
        with self.assertRaises(ValueError): review.instant('2030-01-01T12:00:00')
        for n in (5,True):
            with self.assertRaises(ValueError): self.choose(level=n)
        self.s['availability']['beta']['busy_seconds']=-1
        with self.assertRaises(ValueError): self.choose()

class RoutingTests(unittest.TestCase):
    def test_kind_explicit_and_no_permissions(self):
        c=fixture('route-config.json')
        self.assertEqual(routing.plan({'kind':'code'},c,NOW)['worker'],'builder')
        self.assertEqual(routing.plan({'kind':'code','worker':'editor'},c,NOW)['worker'],'editor')
        self.assertFalse(routing.plan({'kind':'code'},c,NOW)['grants_permission'])
    def test_sensitive_expired_unknown_invalid(self):
        c=fixture('route-config.json')
        self.assertEqual(routing.plan({'kind':'code','sensitive':True},c,NOW)['status'],'controller')
        c['workers']['builder']['expires_at']=NOW
        self.assertEqual(routing.plan({'kind':'code'},c,NOW)['reason'],'worker-expired')
        with self.assertRaises(ValueError): routing.plan({'worker':'unknown'},c,NOW)
        with self.assertRaises(ValueError): routing.plan({'sensitive':'false'},c,NOW)

class AuditTests(Sandbox):
    def test_values_never_reported(self):
        marker='Fictional-'+'Identity-Value';self.put('sample.txt',marker)
        r=release_audit.directory(self.root,[marker.lower()]);self.assertFalse(r['ok'])
        self.assertNotIn(marker,json.dumps(r));self.assertEqual(r['hits'][0]['line'],1)
    def test_fullwidth_private_term(self):
        self.put('sample.txt','ＡＢＣ'+'ＤＥＦ')
        self.assertFalse(release_audit.directory(self.root,['abcdef'])['ok'])
    def test_noreply_not_exempt(self):
        self.put('sample.txt','123+example'+'@'+'users.noreply.github.com')
        self.assertEqual(release_audit.directory(self.root)['hits'][0]['type'],'email')
    def test_binary_not_silently_passed(self):
        (self.root/'data.bin').write_bytes(b'\x00\xff')
        r=release_audit.directory(self.root);self.assertFalse(r['ok'])
        self.assertEqual(r['unchecked'][0]['type'],'binary-or-non-utf8')
    def test_local_path(self):
        self.put('sample.txt','/Use'+'rs/ExampleIdentity/file.md')
        self.assertIn('local-path',[h['type'] for h in release_audit.directory(self.root)['hits']])
    def test_old_versions_and_metadata(self):
        env=dict(os.environ,GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,
                 GIT_AUTHOR_NAME='Example Contributor',GIT_COMMITTER_NAME='Example Contributor',
                 GIT_AUTHOR_EMAIL='author'+'@'+'example.invalid',GIT_COMMITTER_EMAIL='author'+'@'+'example.invalid')
        def git(*args):
            return subprocess.check_output(['git','-C',str(self.root),*args],env=env,stderr=subprocess.PIPE)
        git('init','--quiet');marker='Historical-'+'Private-Marker';self.put('sample.txt',marker)
        git('add','sample.txt');git('commit','--quiet','-m','initial example');first=git('rev-parse','HEAD').decode().strip()
        self.put('sample.txt','safe replacement');git('add','sample.txt');git('commit','--quiet','-m','replace example')
        r=release_audit.history(self.root/'.git',[marker.lower()]);self.assertEqual(r['coverage']['commits'],2)
        self.assertTrue(any(h.get('commit')==first and h['type']=='private-term' for h in r['hits']))
        self.assertTrue(any(h['type']=='identity-metadata' for h in r['hits']));self.assertNotIn(marker,json.dumps(r))

class CLITests(Sandbox):
    def cli(self,*args):
        return subprocess.run([sys.executable,'-B','-m','orangehouse',*args],cwd=BASE,capture_output=True,text=True)
    def test_review_example(self):
        r=self.cli('review','--config','examples/review-config.json','--state','examples/review-state.json',
                   '--worker','alpha','--now',NOW)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertEqual(json.loads(r.stdout)['provider'],'beta')
    def test_manifest_exclusive_creation(self):
        self.put('a.md','example');out=str(self.root/'manifest.json')
        args=('evidence','make','--root',str(self.root),'--output',out,'a.md')
        self.assertEqual(self.cli(*args).returncode,0);previous=Path(out).read_bytes()
        self.assertEqual(self.cli(*args).returncode,2);self.assertEqual(Path(out).read_bytes(),previous)
    def test_required_terms_and_binary_exit(self):
        self.assertEqual(self.cli('audit','--root',str(self.root),'--require-terms').returncode,2)
        (self.root/'data.bin').write_bytes(b'\x00\xff')
        self.assertEqual(self.cli('audit','--root',str(self.root)).returncode,2)

if __name__=='__main__': unittest.main()
