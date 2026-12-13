"""Realtime type encoding is explicit, immutable, and separate from offline state."""
import copy
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools import validate as profile


class LiveStateTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name);(self.root/'state').mkdir();self.data=b'fixture component stream';(self.root/'state/component.bin').write_bytes(self.data)
        processing=dict(mode='offline',sampleRate=48000,blockFrames=128,sampleFormat='float32',inputChannels=2,outputChannels=2,latencySamples=7,tailSamples=0,warmupFrames=4096)
        self.base=dict(kind='recipe',id='urn:example:recipe:offline',revision='one',name='Offline',toners=[],completeness='complete',files=[dict(key='component',bytes=len(self.data),fingerprint=profile.file_fingerprint(self.data))],dependencies=[dict(key='plugin',kind='plugin',format='vst3',name='Fixture',classId='1'*32,authoredVersion='1')],stages=[dict(id='effect',name='Effect',bypass=False,implementation=dict(type='org.tonepak.vst3-component-state',version='0.1-draft.1',settings=dict(dependencyKey='plugin',componentStateKey='component',processing=processing)))])
        self.base['fingerprint']=profile.fingerprint(self.base);self.original=copy.deepcopy(self.base)
        stage=copy.deepcopy(self.base['stages'][0]);stage['implementation']['type']=profile.LIVE_STATE_TYPE;stage['implementation']['settings']['processing']['mode']='realtime';del stage['implementation']['settings']['processing']['warmupFrames']
        self.live=dict(kind='adaptation',id='urn:example:recipe:live',revision='one',name='Live',toners=[],completeness='complete',base=self.ref(self.base),files=copy.deepcopy(self.base['files']),dependencies=copy.deepcopy(self.base['dependencies']),edits=[dict(op='replace-stage',stageId='effect',stage=stage)])
        self.doc=dict(format='tonepak-directory-draft-1',id='urn:example:pak:live',revision='one',name='Live fixture',curators=[],recipes=[self.base,self.live],tones=[dict(id='live',name='Live',preferred={})],resources=[]);self.seal()

    def ref(self,r):return {key:r[key] for key in ('id','revision','fingerprint')}
    def seal(self):
        self.live['fingerprint']=profile.fingerprint(self.live);self.doc['tones'][0]['preferred']=self.ref(self.live);self.doc['resources']=[dict(recipe=self.ref(r),key='component',path='state/component.bin') for r in [self.base,self.live]];self.doc['fingerprint']=profile.fingerprint(self.doc);(self.root/'tonepak.json').write_text(json.dumps(self.doc)+'\n')

    def test_replacement_keeps_base_exact_and_live_stage_state_owner_explicit(self):
        loaded=profile.load_pak(self.root);resolved=profile.validate(loaded);self.assertEqual(loaded['recipes'][0],self.original);stage=resolved[profile.recipe_key(self.live)]['stages'][0];self.assertEqual(stage['id'],'effect');self.assertEqual(stage['stateSource']['recipe'],self.ref(self.live));self.assertEqual(stage['dependencySource']['recipe'],self.ref(self.live));self.assertEqual(loaded.authored_files[profile.file_binding(self.live,'component')],self.data)

    def test_song_state_is_separately_selected_and_keeps_its_exact_base(self):
        stage = self.live["edits"][0]["stage"]
        stage["implementation"]["type"] = profile.SONG_STATE_TYPE
        self.seal()
        document = profile.load_pak(self.root)
        resolved = profile.validate(document)
        selected = profile.recipe_key(self.live)
        song_type = (profile.SONG_STATE_TYPE, "0.1-draft.1")
        fixed_type = (profile.LIVE_STATE_TYPE, "0.1-draft.1")
        self.assertEqual(document["recipes"][0], self.original)
        self.assertEqual(profile.check_types(document, resolved, selected, [fixed_type])["status"], "unmet")
        self.assertEqual(profile.check_types(document, resolved, selected, [song_type])["status"], "met")
        self.assertEqual(resolved[selected]["stages"][0]["stateSource"]["recipe"], self.ref(self.live))
        stage["implementation"]["settings"]["processing"]["warmupFrames"] = 4096
        self.seal()
        with self.assertRaisesRegex(ValueError, "schema"):
            profile.load_pak(self.root)

    def test_realtime_mode_has_no_offline_warmup_or_parameter_escape(self):
        processing=self.live['edits'][0]['stage']['implementation']['settings']['processing']
        processing['mode']='offline';self.seal()
        with self.assertRaisesRegex(ValueError,'schema'):profile.load_pak(self.root)
        processing['mode']='realtime';processing['warmupFrames']=4096;self.seal()
        with self.assertRaisesRegex(ValueError,'schema'):profile.load_pak(self.root)
        del processing['warmupFrames'];self.live['edits'].append(dict(op='set-vst3-parameter',stageId='effect',nativeId=1,domain='normalized-millionths',value=500000));self.seal()
        with self.assertRaisesRegex(ValueError,'native parameter edit requires'):profile.validate(profile.load_pak(self.root))

    def test_song_state_version_declares_selectable_plugin_maxima(self):
        implementation = self.live["edits"][0]["stage"]["implementation"]
        processing = implementation["settings"]["processing"]
        implementation.update(type=profile.SONG_STATE_TYPE, version=profile.FLEXIBLE_SONG_STATE_VERSION)
        for declaration in (128, [64, 128, 256], {"minimum": 64, "maximum": 512}):
            processing.update(blockFrames=declaration, preferredBlockFrames=128)
            self.seal()
            profile.validate(profile.load_pak(self.root))
        del processing["blockFrames"]
        self.seal()
        profile.validate(profile.load_pak(self.root))
        processing["blockFrames"] = [64, 256]
        self.seal()
        with self.assertRaisesRegex(ValueError, "preferred.*outside"):
            profile.validate(profile.load_pak(self.root))
        processing["blockFrames"] = {"minimum": 256, "maximum": 64}
        self.seal()
        with self.assertRaisesRegex(ValueError, "minimum.*exceeds"):
            profile.validate(profile.load_pak(self.root))
        implementation["version"] = "0.1-draft.1"
        self.seal()
        with self.assertRaisesRegex(ValueError, "schema"):
            profile.load_pak(self.root)

    def test_live_stage_requires_own_file_and_plugin_declarations(self):
        del self.live['files'];self.seal()
        with self.assertRaisesRegex(ValueError,'file declarations disagree'):profile.load_pak(self.root)

    def test_unbounded_tail_requires_flexible_song_state(self):
        implementation = self.live["edits"][0]["stage"]["implementation"]
        processing = implementation["settings"]["processing"]
        implementation.update(type=profile.SONG_STATE_TYPE, version=profile.FLEXIBLE_SONG_STATE_VERSION)
        processing["tailSamples"] = 4294967295
        self.seal()
        profile.validate(profile.load_pak(self.root))

        processing["tailSamples"] = 128
        self.seal()
        with self.assertRaisesRegex(ValueError, "schema"):
            profile.load_pak(self.root)

        processing["tailSamples"] = 4294967295
        implementation["version"] = "0.1-draft.1"
        for kind in (profile.SONG_STATE_TYPE, profile.LIVE_STATE_TYPE):
            implementation["type"] = kind
            self.seal()
            with self.assertRaisesRegex(ValueError, "schema"):
                profile.load_pak(self.root)


if __name__=='__main__':unittest.main()
