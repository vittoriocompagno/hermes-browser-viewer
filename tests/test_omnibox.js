const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const html = fs.readFileSync('web/index.html', 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];
function viewer() {
  const elements = {};
  function element(id) {
    return elements[id] ||= {id, value: '', hidden: false, dataset: {}, checked: false,
      classList: {add(){}, remove(){}, toggle(){}}, style: {setProperty(){}},
      setCustomValidity(s){this.validationMessage = s}, reportValidity(){}, focus(){}, select(){},
      getContext(){return {}}, querySelector(){return {textContent:''}}, setAttribute(){},
      addEventListener(){}, append(){}, appendChild(){}, remove(){}, click(){this.onclick?.()}};
  }
  const document = {getElementById: element, body: element('body'), addEventListener(){}, createElement(){return element('created')}};
  const context = vm.createContext({document, URL, URLSearchParams, location: {search:'', protocol:'http:', host:'localhost'},
    MutationObserver: class {observe(){}}, matchMedia: () => ({matches:false}),
    navigator:{}, history:{}, setTimeout, clearTimeout, addEventListener(){}, alert(){}, confirm(){return true},
    fetch: () => new Promise(() => {})});
  vm.runInContext(script, context);
  vm.runInContext("ws = {readyState: 1, send: s => sent.push(JSON.parse(s))}; tabs = [{id:'a',url:'about:blank',idx:1},{id:'b',url:'about:blank',idx:2}]; active = 'a';", Object.assign(context, {sent:[]}));
  return {context, elements, run: s => vm.runInContext(s, context), sent: context.sent};
}
function submit(v, text) {
  v.elements.navurl.value = text;
  v.elements.navform.onsubmit({preventDefault(){}});
}
test('colon search operators submit as Google search', () => {
  for (const text of ['site:example.com', 'intitle:browser']) {
    const v = viewer(); v.run('editAddress()'); submit(v, text);
    assert.equal(v.sent.at(-1)?.url, 'https://www.google.com/search?q=' + encodeURIComponent(text));
  }
});

test('delayed navigation acknowledgement preserves newer edit', () => {
  const v = viewer(); v.run('editAddress()'); submit(v, 'example.com');
  v.elements.navurl.value = 'new draft'; v.elements.navurl.oninput();
  v.run("onMsg({t:'navigated', tab:'a'})");
  assert.equal(v.elements.navform.hidden, false);
  assert.equal(v.elements.navurl.value, 'new draft');
});

test('new tab clears earlier custom validation error', () => {
  const v = viewer(); v.run('editAddress()'); submit(v, 'javascript:alert(1)');
  assert.notEqual(v.elements.navurl.validationMessage, '');
  v.run("onMsg({t:'new_tab', tab:'b'})");
  assert.equal(v.elements.navurl.validationMessage, '');
});

test('unchanged submission closes on acknowledgement', () => {
  const v = viewer(); v.run('editAddress()'); submit(v, 'example.com');
  v.run("onMsg({t:'navigated', tab:'a'})");
  assert.equal(v.elements.navform.hidden, true);
});
test('older acknowledgement cannot close later submission', () => {
  const v = viewer(); v.run('editAddress()'); submit(v, 'example.com');
  v.elements.navurl.value = 'other.example'; v.elements.navurl.oninput(); submit(v, 'other.example');
  v.run("onMsg({t:'navigated', tab:'a'})");
  assert.equal(v.elements.navform.hidden, false);
  v.run("onMsg({t:'navigated', tab:'a'})");
  assert.equal(v.elements.navform.hidden, true);
});
test('unsafe protocols remain rejected', () => {
  for (const text of ['javascript:alert(1)', 'file:///etc/passwd', 'data:text/html,unsafe', 'http://user:pass@example.com']) {
    const v = viewer(); v.run('editAddress()'); submit(v, text);
    assert.equal(v.sent.filter(m => m.t === 'navigate').length, 0, text);
    assert.ok(v.elements.navurl.validationMessage, text);
  }
});

test('unrelated error cannot let old acknowledgement close newer submission', () => {
  const v = viewer(); v.run('editAddress()'); submit(v, 'example.com');
  v.run("onMsg({t:'action_error', u:'error'})");
  v.elements.navurl.value = 'other.example'; v.elements.navurl.oninput(); submit(v, 'other.example');
  v.run("onMsg({t:'navigated', tab:'a'})");
  assert.equal(v.elements.navform.hidden, false);
});
