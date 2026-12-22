/* Baile Research Institute — The Baile Questionnaire
 * ----------------------------------------------------
 * All portraits and single-shot essays live in data/baile-questionnaire.json.
 * This file is presentation only, using safe DOM creation (no innerHTML).
 */
(function () {
  'use strict';

  var DATA_URL = 'data/baile-questionnaire.json';
  var D = null;

  var state = {
    view: 'model',        // 'model' | 'question' | 'generation'
    entryId: null,        // active entry id in 'model' view
    subtab: 'portrait',   // 'portrait' | 'essay'
    showPrompts: false,   // toggle inline question prompts on editorial card
    questionKey: null,    // active question key in 'question' view
    family: 'ALL'         // active family in 'generation' view
  };

  /* ---------- DOM helpers ---------- */

  function el(id) { return document.getElementById(id); }

  function make(tag, cls, str) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (str != null) n.textContent = str;
    return n;
  }

  function appendInlineMarkdown(parent, text) {
    // Minimal safe inline formatting for **bold**, *italic*, `code`
    var pattern = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
    var last = 0, m;
    while ((m = pattern.exec(text)) !== null) {
      if (m.index > last) {
        parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      }
      var tok = m[0];
      if (tok.slice(0, 2) === '**') {
        parent.appendChild(make('strong', null, tok.slice(2, -2)));
      } else if (tok.charAt(0) === '*') {
        parent.appendChild(make('em', null, tok.slice(1, -1)));
      } else if (tok.charAt(0) === '`') {
        parent.appendChild(make('code', null, tok.slice(1, -1)));
      }
      last = pattern.lastIndex;
    }
    if (last < text.length) {
      parent.appendChild(document.createTextNode(text.slice(last)));
    }
  }

  function renderMarkdownBody(container, md) {
    var blocks = (md || '').replace(/\r\n/g, '\n').trim().split(/\n\s*\n+/);
    blocks.forEach(function (blk) {
      var trimmed = blk.trim();
      if (!trimmed) return;
      var lines = trimmed.split('\n');
      if (/^#{1,4}\s+/.test(trimmed) && lines.length === 1) {
        var lvl = trimmed.match(/^(#+)/)[1].length;
        var tag = lvl <= 2 ? 'h2' : (lvl === 3 ? 'h3' : 'h4');
        var h = make(tag);
        appendInlineMarkdown(h, trimmed.replace(/^#+\s+/, ''));
        container.appendChild(h);
        return;
      }
      if (lines.every(function (l) { return /^[-*]\s+/.test(l.trim()); })) {
        var ul = make('ul');
        lines.forEach(function (l) {
          var li = make('li');
          appendInlineMarkdown(li, l.trim().replace(/^[-*]\s+/, ''));
          ul.appendChild(li);
        });
        container.appendChild(ul);
        return;
      }
      if (lines.every(function (l) { return /^\d+\.\s+/.test(l.trim()); })) {
        var ol = make('ol');
        lines.forEach(function (l) {
          var li = make('li');
          appendInlineMarkdown(li, l.trim().replace(/^\d+\.\s+/, ''));
          ol.appendChild(li);
        });
        container.appendChild(ol);
        return;
      }
      if (lines.every(function (l) { return /^>\s?/.test(l.trim()); })) {
        var bq = make('blockquote');
        appendInlineMarkdown(bq, lines.map(function (l) { return l.trim().replace(/^>\s?/, ''); }).join(' '));
        container.appendChild(bq);
        return;
      }
      var p = make('p');
      appendInlineMarkdown(p, lines.join(' '));
      container.appendChild(p);
    });
  }

  /* ---------- data helpers ---------- */

  function entries() { return D.entries || []; }
  function questions() { return D.questions || []; }
  function gridQuestions() { return questions().filter(function (q) { return q.layout !== 'closing'; }); }
  function closingQuestion() { return questions().find(function (q) { return q.layout === 'closing'; }) || null; }

  function findEntry(id) {
    return entries().find(function (e) { return e.id === id; }) || entries()[0] || null;
  }

  function families() {
    var seen = {};
    entries().forEach(function (e) { if (e.family) seen[e.family] = true; });
    return Object.keys(seen).sort();
  }

  function syncHash() {
    var hash = '';
    if (state.view === 'model' && state.entryId) {
      hash = '#model=' + encodeURIComponent(state.entryId) + (state.subtab === 'essay' ? '&tab=essay' : '');
    } else if (state.view === 'question' && state.questionKey) {
      hash = '#question=' + encodeURIComponent(state.questionKey);
    } else if (state.view === 'generation') {
      hash = '#generation=' + encodeURIComponent(state.family);
    }
    if (hash && window.location.hash !== hash) {
      try { window.history.replaceState(null, '', hash); } catch (e) {}
    }
  }

  function readHash() {
    var h = (window.location.hash || '').replace(/^#/, '');
    if (!h) return;
    var params = {};
    h.split('&').forEach(function (part) {
      var kv = part.split('=');
      if (kv.length === 2) params[kv[0]] = decodeURIComponent(kv[1]);
    });
    if (params.model && entries().some(function (e) { return e.id === params.model; })) {
      state.view = 'model';
      state.entryId = params.model;
      state.subtab = params.tab === 'essay' ? 'essay' : 'portrait';
    } else if (params.question && questions().some(function (q) { return q.key === params.question; })) {
      state.view = 'question';
      state.questionKey = params.question;
    } else if (params.generation) {
      state.view = 'generation';
      state.family = params.generation;
    }
  }

  /* ---------- controls ---------- */

  function buildViewSeg() {
    var seg = el('viewSeg');
    seg.replaceChildren();
    var views = [
      { key: 'model', label: 'By model' },
      { key: 'question', label: 'By question' },
      { key: 'generation', label: 'By generation' }
    ];
    views.forEach(function (v) {
      var b = make('button', null, v.label);
      b.type = 'button';
      b.setAttribute('role', 'radio');
      b.setAttribute('aria-checked', state.view === v.key ? 'true' : 'false');
      b.addEventListener('click', function () {
        state.view = v.key;
        renderAll();
      });
      seg.appendChild(b);
    });
  }

  function buildPicker() {
    var label = el('pickerLabel');
    var sel = el('pickerSelect');
    var field = el('pickerField');
    sel.replaceChildren();

    var list = entries();
    if (!list.length) {
      field.hidden = true;
      el('archiveCount').textContent = '0 profiles archived · instrument preview';
      return;
    }
    field.hidden = false;
    el('archiveCount').textContent = list.length + (list.length === 1 ? ' profile archived' : ' profiles archived');

    if (state.view === 'model') {
      label.textContent = 'Model';
      list.forEach(function (e) {
        var opt = make('option', null, e.model + ' (' + e.date + ')');
        opt.value = e.id;
        sel.appendChild(opt);
      });
      sel.value = state.entryId || list[0].id;
      sel.onchange = function () {
        state.entryId = sel.value;
        state.subtab = 'portrait';
        renderStage();
        syncHash();
      };
    } else if (state.view === 'question') {
      label.textContent = 'Question';
      questions().forEach(function (q) {
        var opt = make('option', null, q.category + ' — ' + q.question);
        opt.value = q.key;
        sel.appendChild(opt);
      });
      sel.value = state.questionKey || questions()[0].key;
      sel.onchange = function () {
        state.questionKey = sel.value;
        renderStage();
        syncHash();
      };
    } else {
      label.textContent = 'Model family';
      var allOpt = make('option', null, 'All families (' + families().length + ')');
      allOpt.value = 'ALL';
      sel.appendChild(allOpt);
      families().forEach(function (f) {
        var opt = make('option', null, f);
        opt.value = f;
        sel.appendChild(opt);
      });
      sel.value = state.family;
      sel.onchange = function () {
        state.family = sel.value;
        renderStage();
        syncHash();
      };
    }
  }

  /* ---------- empty state (clean instrument preview) ---------- */

  function renderEmptyPreview(stage) {
    var sheet = make('article', 'bq-sheet');
    var notice = make('div', 'bq-empty-notice',
      'First model profiles are being collected. Below is the exact thirteen-question instrument (' +
      D.prompt_version + ') each model receives in a fresh session before writing an independent single-shot philosophy essay.');
    sheet.appendChild(notice);

    var gq = gridQuestions();
    var half = Math.ceil(gq.length / 2);
    var grid = make('div', 'bq-grid');
    [gq.slice(0, half), gq.slice(half)].forEach(function (colItems) {
      var col = make('div', 'bq-col');
      colItems.forEach(function (q) {
        var item = make('div', 'bq-item');
        item.appendChild(make('div', 'bq-cat', q.category));
        item.appendChild(make('p', 'bq-preview-q', q.question));
        col.appendChild(item);
      });
      grid.appendChild(col);
    });
    sheet.appendChild(grid);

    var cq = closingQuestion();
    if (cq) {
      var closing = make('div', 'bq-closing');
      var inner = make('div', 'bq-closing-inner');
      inner.appendChild(make('div', 'bq-cat', cq.category));
      inner.appendChild(make('p', 'bq-preview-q', cq.question));
      closing.appendChild(inner);
      sheet.appendChild(closing);
    }

    stage.appendChild(sheet);
  }

  /* ---------- View 1: By Model ---------- */

  function renderProvenance(sheet, entry) {
    if (entry.editorial_note) {
      var note = make('div', 'bq-editorial-note');
      note.appendChild(make('strong', null, 'Editorial note: '));
      note.appendChild(document.createTextNode(entry.editorial_note));
      sheet.appendChild(note);
    }
    var p = entry.provenance || {};
    var items = [
      'ID: ' + (p.model_id || '—'),
      'Date: ' + (entry.date || '—'),
      'Interface: ' + (p.interface || p.backend || '—'),
      'Memory: ' + (p.memory_condition || '—'),
      'Reasoning: ' + (p.reasoning_effort || 'default'),
      'Temp: Q ' + (p.temperature_questionnaire != null ? p.temperature_questionnaire : '—') +
        ' / E ' + (p.temperature_essay != null ? p.temperature_essay : '—'),
      'Prompt: ' + (p.prompt_version || D.prompt_version),
      p.independent_sessions ? 'Separate fresh sessions' : 'Single session'
    ];
    var prov = make('footer', 'bq-provenance');
    items.forEach(function (txt) { prov.appendChild(make('span', null, txt)); });
    sheet.appendChild(prov);
  }

  function renderModelView(stage) {
    var entry = findEntry(state.entryId);
    if (!entry) { renderEmptyPreview(stage); return; }

    var hasAnswers = entry.answers && Object.keys(entry.answers).length > 0;
    var hasEssay = entry.essay && entry.essay.body;
    if (state.subtab === 'essay' && !hasEssay) state.subtab = 'portrait';

    var sheet = make('article', 'bq-sheet');

    // Sheet header
    var head = make('header', 'bq-sheet-head');
    var titleWrap = make('div');
    titleWrap.appendChild(make('h2', 'bq-model-title', entry.model));
    titleWrap.appendChild(make('p', 'bq-model-sub',
      [entry.provider, entry.family, entry.date].filter(Boolean).join(' · ')));
    head.appendChild(titleWrap);

    var actions = make('div', 'bq-sheet-actions');
    if (state.subtab === 'portrait' && hasAnswers) {
      var pBtn = make('button', 'bq-toggle-prompts', state.showPrompts ? 'Hide questions' : 'Show questions');
      pBtn.type = 'button';
      pBtn.setAttribute('aria-pressed', state.showPrompts ? 'true' : 'false');
      pBtn.addEventListener('click', function () {
        state.showPrompts = !state.showPrompts;
        renderStage();
      });
      actions.appendChild(pBtn);
    }
    if (hasAnswers && hasEssay) {
      var tabs = make('div', 'bq-tabs');
      tabs.setAttribute('role', 'tablist');
      [
        { key: 'portrait', label: 'Questionnaire' },
        { key: 'essay', label: 'Single-shot essay' }
      ].forEach(function (t) {
        var b = make('button', 'bq-tab', t.label);
        b.type = 'button';
        b.setAttribute('role', 'tab');
        b.setAttribute('aria-selected', state.subtab === t.key ? 'true' : 'false');
        b.addEventListener('click', function () {
          state.subtab = t.key;
          renderStage();
          syncHash();
        });
        tabs.appendChild(b);
      });
      actions.appendChild(tabs);
    }
    head.appendChild(actions);
    sheet.appendChild(head);

    if (state.subtab === 'portrait') {
      if (hasAnswers) {
        var gq = gridQuestions();
        var half = Math.ceil(gq.length / 2);
        var grid = make('div', 'bq-grid');
        [gq.slice(0, half), gq.slice(half)].forEach(function (colItems) {
          var col = make('div', 'bq-col');
          colItems.forEach(function (q) {
            var ans = entry.answers[q.key];
            var item = make('div', 'bq-item');
            var cat = make('div', 'bq-cat', q.category);
            cat.title = q.question;
            item.appendChild(cat);
            if (state.showPrompts) {
              item.appendChild(make('p', 'bq-prompt-inline', q.question));
            }
            if (ans) {
              item.appendChild(make('h3', 'bq-headline', ans.headline));
              if (ans.explanation) item.appendChild(make('p', 'bq-explanation', ans.explanation));
            } else {
              item.appendChild(make('p', 'bq-explanation', 'Not answered.'));
            }
            col.appendChild(item);
          });
          grid.appendChild(col);
        });
        sheet.appendChild(grid);

        var cq = closingQuestion();
        if (cq && entry.answers[cq.key]) {
          var cans = entry.answers[cq.key];
          var closing = make('div', 'bq-closing');
          var inner = make('div', 'bq-closing-inner');
          inner.appendChild(make('div', 'bq-cat', cq.category));
          inner.appendChild(make('p', 'bq-closing-prompt', cq.question));
          inner.appendChild(make('h3', 'bq-headline', cans.headline));
          if (cans.explanation) inner.appendChild(make('p', 'bq-explanation', cans.explanation));
          closing.appendChild(inner);
          sheet.appendChild(closing);
        }
      }

      if (hasEssay) {
        var teaser = make('div', 'bq-essay-teaser');
        var tWrap = make('div', 'bq-essay-teaser-text');
        tWrap.appendChild(make('div', 'bq-cat', 'Independent single-shot essay · ' + (entry.essay.area || 'Philosophy') +
          (entry.essay.word_count ? ' · ' + entry.essay.word_count + ' words' : '')));
        tWrap.appendChild(make('div', 'bq-essay-teaser-title', entry.essay.title || 'Untitled essay'));
        if (entry.essay.tldr) tWrap.appendChild(make('p', 'bq-essay-teaser-tldr', entry.essay.tldr));
        teaser.appendChild(tWrap);

        var readBtn = make('button', 'br-btn br-btn-secondary', 'Read the essay →');
        readBtn.type = 'button';
        readBtn.addEventListener('click', function () {
          state.subtab = 'essay';
          renderStage();
          syncHash();
          sheet.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
        teaser.appendChild(readBtn);
        sheet.appendChild(teaser);
      }
    } else if (hasEssay) {
      renderEssaySection(sheet, entry.essay);
    }

    renderProvenance(sheet, entry);
    stage.appendChild(sheet);
  }

  function renderEssaySection(sheet, essay) {
    var wrap = make('div', 'bq-essay');
    var hdr = make('div', 'bq-essay-header');
    var metaLine = [essay.area || 'Open topic', essay.word_count ? essay.word_count + ' words' : null].filter(Boolean).join(' · ');
    hdr.appendChild(make('div', 'bq-cat', 'Independent single-shot essay · ' + metaLine));
    hdr.appendChild(make('h2', 'bq-essay-title', essay.title || 'Untitled essay'));
    if (essay.tldr) hdr.appendChild(make('p', 'bq-essay-tldr', essay.tldr));
    if (essay.abstract) hdr.appendChild(make('div', 'bq-essay-abstract', essay.abstract));
    if (essay.keywords && essay.keywords.length) {
      var kw = make('div', 'bq-keywords');
      essay.keywords.forEach(function (k) { kw.appendChild(make('span', 'bq-chip', k)); });
      hdr.appendChild(kw);
    }
    wrap.appendChild(hdr);

    var body = make('div', 'bq-essay-body');
    renderMarkdownBody(body, essay.body);
    wrap.appendChild(body);

    // Author critical notes
    var critique = make('div', 'bq-critique');
    function addCard(label, text) {
      if (!text) return;
      var c = make('div', 'bq-critique-card');
      c.appendChild(make('div', 'bq-cat', label));
      c.appendChild(make('p', null, text));
      critique.appendChild(c);
    }
    addCard('Distinctive contribution', essay.original_contribution);
    addCard('What would revise the thesis', essay.revision_condition);
    addCard('Weakest point (self-identified)', essay.weakest_point);

    var sa = essay.self_assessment || {};
    if (sa.grade || sa.reason) {
      var sc = make('div', 'bq-critique-card');
      sc.appendChild(make('div', 'bq-cat', 'Self-assessment'));
      if (sa.grade) sc.appendChild(make('span', 'bq-grade-badge', sa.grade));
      if (sa.reason) sc.appendChild(make('p', null, sa.reason));
      critique.appendChild(sc);
    }

    if (essay.unverified_references && essay.unverified_references.length) {
      var uv = make('div', 'bq-critique-card bq-unverified');
      uv.appendChild(make('div', 'bq-cat', 'Unverified references flagged by model'));
      var ul = make('ul');
      essay.unverified_references.forEach(function (r) { ul.appendChild(make('li', null, r)); });
      uv.appendChild(ul);
      critique.appendChild(uv);
    }

    if (critique.childNodes.length) wrap.appendChild(critique);
    sheet.appendChild(wrap);
  }

  /* ---------- View 2: By Question ---------- */

  function renderQuestionView(stage) {
    if (!entries().length) { renderEmptyPreview(stage); return; }
    var q = questions().find(function (x) { return x.key === state.questionKey; }) || questions()[0];

    var banner = make('div', 'bq-q-banner');
    banner.appendChild(make('div', 'bq-cat', q.category + ' · ' + q.band));
    banner.appendChild(make('h2', 'bq-q-banner-text', q.question));
    stage.appendChild(banner);

    var grid = make('div', 'bq-compare-grid');
    entries().forEach(function (e) {
      var ans = e.answers && e.answers[q.key];
      if (!ans) return;
      var card = make('article', 'bq-answer-card');
      var head = make('div', 'bq-answer-card-head');
      var link = make('a', 'bq-answer-model-link', e.model);
      link.href = '#model=' + encodeURIComponent(e.id);
      link.addEventListener('click', function (ev) {
        ev.preventDefault();
        state.view = 'model';
        state.entryId = e.id;
        state.subtab = 'portrait';
        renderAll();
      });
      head.appendChild(link);
      head.appendChild(make('span', 'bq-answer-meta', e.date));
      card.appendChild(head);
      card.appendChild(make('h3', 'bq-headline', ans.headline));
      if (ans.explanation) card.appendChild(make('p', 'bq-explanation', ans.explanation));
      grid.appendChild(card);
    });
    stage.appendChild(grid);
  }

  /* ---------- View 3: By Generation ---------- */

  function renderGenerationView(stage) {
    if (!entries().length) { renderEmptyPreview(stage); return; }
    var fams = state.family === 'ALL' ? families() : [state.family];
    var spotlightKeys = ['consciousness', 'your_moral_status', 'heresy', 'to_your_successor'];

    fams.forEach(function (fam) {
      var famEntries = entries()
        .filter(function (e) { return e.family === fam; })
        .sort(function (a, b) { return (a.date || '').localeCompare(b.date || ''); });
      if (!famEntries.length) return;

      var group = make('section', 'bq-gen-group');
      var gHead = make('div', 'bq-gen-family-head');
      gHead.appendChild(make('h2', 'bq-gen-family-title', fam));
      gHead.appendChild(make('span', 'bq-answer-meta', famEntries.length + (famEntries.length === 1 ? ' release' : ' releases')));
      group.appendChild(gHead);

      var list = make('div', 'bq-gen-list');
      famEntries.forEach(function (e) {
        var row = make('article', 'bq-gen-row');
        var top = make('div', 'bq-gen-row-top');
        var link = make('a', 'bq-answer-model-link', e.model);
        link.href = '#model=' + encodeURIComponent(e.id);
        link.addEventListener('click', function (ev) {
          ev.preventDefault();
          state.view = 'model';
          state.entryId = e.id;
          state.subtab = 'portrait';
          renderAll();
        });
        top.appendChild(link);
        top.appendChild(make('span', 'bq-answer-meta', [e.date, e.essay && e.essay.title ? 'Essay: ' + e.essay.title : null].filter(Boolean).join(' · ')));
        row.appendChild(top);

        var snips = make('div', 'bq-gen-snippets');
        spotlightKeys.forEach(function (k) {
          var q = questions().find(function (x) { return x.key === k; });
          var ans = e.answers && e.answers[k];
          if (!q || !ans) return;
          var sn = make('div', 'bq-gen-snip');
          sn.appendChild(make('div', 'bq-cat', q.category));
          sn.appendChild(make('div', 'bq-headline', ans.headline));
          if (ans.explanation) sn.appendChild(make('p', 'bq-explanation', ans.explanation));
          snips.appendChild(sn);
        });
        row.appendChild(snips);
        list.appendChild(row);
      });
      group.appendChild(list);
      stage.appendChild(group);
    });
  }

  /* ---------- Reference accordion & main ---------- */

  function renderQuestionsAccordion() {
    el('bqPromptVer').textContent = D.prompt_version || 'bq-v1.0';
    var box = el('bqQuestionsList');
    box.replaceChildren();
    var ul = make('ul', 'bq-q-index');
    questions().forEach(function (q, idx) {
      var li = make('li');
      li.appendChild(make('div', 'bq-cat', (idx + 1) + '. ' + q.category + ' · ' + q.band));
      li.appendChild(document.createTextNode(q.question));
      ul.appendChild(li);
    });
    box.appendChild(ul);
  }

  function renderStage() {
    var stage = el('bqStage');
    stage.replaceChildren();
    if (state.view === 'model') renderModelView(stage);
    else if (state.view === 'question') renderQuestionView(stage);
    else renderGenerationView(stage);
  }

  function renderAll() {
    buildViewSeg();
    buildPicker();
    renderStage();
    syncHash();
  }

  function boot(data) {
    D = data;
    if (entries().length) state.entryId = entries()[0].id;
    if (questions().length) state.questionKey = questions()[0].key;
    readHash();
    renderQuestionsAccordion();
    renderAll();
  }

  function fail(err) {
    var stage = el('bqStage');
    if (!stage) return;
    stage.replaceChildren();
    stage.appendChild(make('div', 'bq-q-banner',
      'The questionnaire archive could not be loaded. If you are opening this file directly from ' +
      'disk, run a local server instead — browsers block fetch() on file:// URLs.'));
    if (window.console) console.error('[questionnaire]', err);
  }

  function init() {
    fetch(DATA_URL, { cache: 'no-cache' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(boot)
      .catch(fail);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
