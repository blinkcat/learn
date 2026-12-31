(function () {
  "use strict";

  const STORAGE = {
    theme: "tag-atlas:theme",
    progress: "tag-atlas:progress:v1",
    checks: "tag-atlas:checks:v1",
  };

  const COURSE = [
    {
      roman: "I",
      title: "先想清楚",
      subtitle: "概念、词表与分面",
      lessons: [
        {
          id: "01",
          title: "从标签到知识组织",
          summary: "分清概念、术语与记录，知道标签适合表达什么",
          file: "lessons/01-knowledge-organization.html",
          minutes: 18,
        },
        {
          id: "02",
          title: "受控词表",
          summary: "让同义词、范围说明和关系不再混在自由标签里",
          file: "lessons/02-controlled-vocabulary.html",
          minutes: 22,
        },
        {
          id: "03",
          title: "分面分类",
          summary: "把一棵拥挤的分类树拆成几条清晰的检索轴",
          file: "lessons/03-faceted-classification.html",
          minutes: 24,
        },
      ],
    },
    {
      roman: "II",
      title: "让资产可被找到",
      subtitle: "元数据、标准与检索",
      lessons: [
        {
          id: "04",
          title: "在 DAM 中定位标签",
          summary: "资产、版本、字段、权利与工作流各有位置",
          file: "lessons/04-metadata-and-dam.html",
          minutes: 20,
        },
        {
          id: "05",
          title: "从词表到标准",
          summary: "SKOS、NISO 与元数据标准分别解决哪一层问题",
          file: "lessons/05-standards-and-skos.html",
          minutes: 25,
        },
        {
          id: "06",
          title: "检索与界面",
          summary: "从召回率到自然语言查询，把用户意图变成条件",
          file: "lessons/06-search-and-interface.html",
          minutes: 24,
        },
      ],
    },
    {
      roman: "III",
      title: "让它长久工作",
      subtitle: "治理、现状与实现",
      lessons: [
        {
          id: "07",
          title: "治理与变更",
          summary: "合并、废弃、审批和版本：为变化预先设计路径",
          file: "lessons/07-governance.html",
          minutes: 22,
        },
        {
          id: "08",
          title: "读懂 TagStudio",
          summary: "对照源码看现有标签模型的能力和边界",
          file: "lessons/08-tagstudio-model.html",
          minutes: 23,
        },
        {
          id: "09",
          title: "落地蓝图",
          summary: "从逻辑模型、选择器到小范围试点与验收",
          file: "lessons/09-implementation-blueprint.html",
          minutes: 36,
        },
      ],
    },
  ];

  const LESSONS = COURSE.flatMap((module) => module.lessons);
  const total = LESSONS.length;
  const body = document.body;
  const root = body.dataset.root || "./";

  function readJSON(key, fallback) {
    try {
      const raw = window.localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_error) {
      return fallback;
    }
  }

  function writeJSON(key, value) {
    try {
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch (_error) {
      // Reading still works when storage is unavailable (for example, file:// in strict browsers).
    }
  }

  function readString(key, fallback) {
    try {
      return window.localStorage.getItem(key) || fallback;
    } catch (_error) {
      return fallback;
    }
  }

  function writeString(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch (_error) {
      // Theme still switches for this page when storage is unavailable.
    }
  }

  let completed = readJSON(STORAGE.progress, []);
  if (!Array.isArray(completed)) {
    completed = [];
  }
  completed = completed.filter(
    (id, index) => LESSONS.some((lesson) => lesson.id === id) && completed.indexOf(id) === index,
  );

  function persistCompleted() {
    writeJSON(STORAGE.progress, completed);
  }

  function isComplete(id) {
    return completed.includes(id);
  }

  function updateProgressUI() {
    const count = completed.length;
    const percent = Math.round((count / total) * 100);
    document.querySelectorAll("[data-progress-count]").forEach((element) => {
      element.textContent = String(count);
    });
    document.querySelectorAll("[data-progress-total]").forEach((element) => {
      element.textContent = String(total);
    });
    document.querySelectorAll("[data-progress-bar]").forEach((element) => {
      element.style.width = `${percent}%`;
      element.parentElement?.setAttribute("aria-valuenow", String(percent));
    });
    document.querySelectorAll(".nav-link").forEach((link) => {
      const done = isComplete(link.dataset.lesson);
      link.classList.toggle("is-complete", done);
      const state = link.querySelector(".nav-state");
      if (state) {
        state.textContent = done ? "✓" : "";
      }
    });
    document.querySelectorAll(".lesson-card").forEach((card) => {
      const done = isComplete(card.dataset.lesson);
      card.classList.toggle("is-complete", done);
      const state = card.querySelector(".card-state");
      if (state) {
        state.textContent = done ? "✓" : "→";
      }
      const cardStatus = card.querySelector("[data-card-status]");
      if (cardStatus) {
        cardStatus.textContent = done ? "已理解" : "未标记";
      }
    });
    updateFinishButton();
    updateResumeLink();
  }

  function updateFinishButton() {
    const button = document.querySelector("#finish-button");
    if (!button) {
      return;
    }
    const done = isComplete(button.dataset.lesson);
    button.setAttribute("aria-pressed", done ? "true" : "false");
    button.querySelector(".finish-label").textContent = done ? "已标记理解" : "标记本课已理解";
    button.querySelector(".finish-icon").textContent = done ? "✓" : "";
  }

  function updateResumeLink() {
    const link = document.querySelector("#resume-link");
    if (!link) {
      return;
    }
    const next = LESSONS.find((lesson) => !isComplete(lesson.id)) || LESSONS[LESSONS.length - 1];
    const label = link.querySelector("[data-resume-label]");
    const started = completed.length > 0 || Boolean(readString("tag-atlas:visited", ""));
    if (completed.length === total) {
      link.href = `${root}index.html#capstone`;
      if (label) {
        label.textContent = "课程完成 · 查看综合验收";
      }
    } else if (started) {
      link.href = `${root}${next.file}`;
      if (label) {
        label.textContent = `继续学习：${next.id} ${next.title}`;
      }
    } else {
      link.href = `${root}${LESSONS[0].file}`;
      if (label) {
        label.textContent = "从第 01 课开始";
      }
    }
  }

  function toggleLesson(id) {
    if (isComplete(id)) {
      completed = completed.filter((item) => item !== id);
    } else if (LESSONS.some((lesson) => lesson.id === id)) {
      completed = [...completed, id];
    }
    persistCompleted();
    updateProgressUI();
  }

  function setBackdropInert(isInert) {
    // The open drawer is modal on narrow screens: keep the page, skip link and header controls
    // out of the tab order until it closes.
    ["main", ".site-header", ".site-footer", ".skip-link"].forEach((selector) => {
      const element = document.querySelector(selector);
      if (!element) {
        return;
      }
      if ("inert" in element) {
        element.inert = isInert;
      } else if (isInert) {
        element.setAttribute("aria-hidden", "true");
      } else {
        element.removeAttribute("aria-hidden");
      }
    });
  }

  function setupTheme() {
    const button = document.querySelector("#theme-toggle");
    if (!button) {
      return;
    }
    const labels = {
      dark: "切换到浅色主题",
      light: "切换到深色主题",
    };
    const icons = {
      dark:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.42 1.42M17.65 17.65l1.42 1.42M2 12h2M20 12h2M4.93 19.07l1.42-1.42M17.65 6.35l1.42-1.42"/></svg>',
      light:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20.5 14.1A8.5 8.5 0 0 1 9.9 3.5 8.5 8.5 0 1 0 20.5 14.1Z"/></svg>',
    };
    const sync = () => {
      const theme = document.documentElement.dataset.theme === "light" ? "light" : "dark";
      button.innerHTML = icons[theme];
      button.setAttribute("aria-label", labels[theme]);
      button.setAttribute("title", labels[theme]);
    };
    button.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
      document.documentElement.dataset.theme = next;
      writeString(STORAGE.theme, next);
      sync();
    });
    sync();
  }

  function buildNavigation() {
    const container = document.querySelector("#course-navigation");
    if (!container) {
      return;
    }
    const current = body.dataset.page;
    let count = 0;

    container.innerHTML = COURSE.map((module) => {
      const links = module.lessons
        .map((lesson) => {
          const active = lesson.id === current;
          return `<li><a class="nav-link${active ? " is-active" : ""}" href="${root}${lesson.file}" data-lesson="${lesson.id}"${active ? ' aria-current="page"' : ""}><span class="nav-index">${lesson.id}</span><span class="nav-label">${lesson.title}</span><span class="nav-state" aria-hidden="true"></span></a></li>`;
        })
        .join("");
      count += module.lessons.length;
      return `<section class="nav-module" aria-label="${module.title}"><p class="nav-module-label"><b>${module.roman.padStart(2, "0")}</b>${module.title}</p><ul class="nav-list">${links}</ul></section>`;
    }).join("");

    const countNode = document.querySelector("#sidebar-count");
    if (countNode) {
      countNode.textContent = `${total} 课`;
    }
  }

  function setupMobileNavigation() {
    const toggle = document.querySelector("#menu-toggle");
    const scrim = document.querySelector("#nav-scrim");
    const sidebar = document.querySelector("#course-sidebar");
    if (!toggle || !scrim || !sidebar) {
      return;
    }
    const isModal = () => window.matchMedia("(max-width: 900px)").matches;
    const focusable = () =>
      Array.from(sidebar.querySelectorAll('a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])'))
        .filter((element) => !element.hidden && element.getClientRects().length > 0);
    let returnFocusTo = null;
    const close = (restoreFocus = false) => {
      const wasOpen = body.classList.contains("nav-open");
      body.classList.remove("nav-open");
      toggle.setAttribute("aria-expanded", "false");
      if (wasOpen) {
        setBackdropInert(false);
      }
      if (restoreFocus && wasOpen) {
        (returnFocusTo || toggle).focus();
      }
      returnFocusTo = null;
    };
    const open = () => {
      returnFocusTo = document.activeElement instanceof HTMLElement ? document.activeElement : toggle;
      body.classList.add("nav-open");
      toggle.setAttribute("aria-expanded", "true");
      if (isModal()) {
        setBackdropInert(true);
      }
      const first = sidebar.querySelector(".nav-close");
      if (first) {
        first.focus({ preventScroll: true });
      }
    };
    toggle.addEventListener("click", () => {
      if (body.classList.contains("nav-open")) {
        close();
      } else {
        open();
      }
    });
    scrim.addEventListener("click", close);
    sidebar.addEventListener("click", (event) => {
      if (event.target.closest("a")) {
        close();
      }
    });
    const closeButton = sidebar.querySelector(".nav-close");
    if (closeButton) {
      closeButton.addEventListener("click", () => close(true));
    }
    document.addEventListener("keydown", (event) => {
      if (!body.classList.contains("nav-open")) {
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        close(true);
        return;
      }
      if (event.key === "Tab" && isModal()) {
        const elements = focusable();
        if (!elements.length) {
          event.preventDefault();
          return;
        }
        const first = elements[0];
        const last = elements[elements.length - 1];
        if (event.shiftKey && (document.activeElement === first || !sidebar.contains(document.activeElement))) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && (document.activeElement === last || !sidebar.contains(document.activeElement))) {
          event.preventDefault();
          first.focus();
        }
      }
    });
    window.addEventListener("resize", () => {
      if (window.innerWidth > 900) {
        close();
      }
    });
  }

  function buildLessonFinish() {
    const holder = document.querySelector("#lesson-complete");
    if (!holder) {
      return;
    }
    const lessonId = body.dataset.page;
    holder.innerHTML = `<div class="lesson-finish"><button type="button" class="finish-button" id="finish-button" data-lesson="${lessonId}" aria-pressed="false"><span class="finish-icon" aria-hidden="true"></span><span class="finish-label">标记本课已理解</span></button><span class="finish-note">进度只保存在当前浏览器，不会上传。</span></div>`;
    document.querySelector("#finish-button").addEventListener("click", () => {
      toggleLesson(lessonId);
    });
  }

  function buildPagination() {
    const holder = document.querySelector("#lesson-pagination");
    if (!holder) {
      return;
    }
    const index = LESSONS.findIndex((lesson) => lesson.id === body.dataset.page);
    if (index < 0) {
      return;
    }
    const previous = LESSONS[index - 1];
    const next = LESSONS[index + 1];
    holder.innerHTML = `
      ${
        previous
          ? `<a class="page-link" href="${previous.file.replace(/^lessons\//, "")}"><small>← 上一课 · ${previous.id}</small><strong>${previous.title}</strong></a>`
          : `<a class="page-link" href="${root}index.html"><small>← 返回</small><strong>课程总览</strong></a>`
      }
      ${
        next
          ? `<a class="page-link is-next" href="${next.file.replace(/^lessons\//, "")}"><small>下一课 · ${next.id} →</small><strong>${next.title}</strong></a>`
          : `<a class="page-link is-next" href="${root}index.html#capstone"><small>课程终点 →</small><strong>查看综合实践</strong></a>`
      }
    `;
  }

  function setupCodeCopy() {
    document.querySelectorAll(".code-block").forEach((block) => {
      const button = block.querySelector(".copy-button");
      const code = block.querySelector("pre code");
      if (!button || !code) {
        return;
      }
      let timer = 0;
      button.addEventListener("click", async () => {
        const original = button.textContent;
        let copied = false;
        try {
          await navigator.clipboard.writeText(code.textContent);
          copied = true;
        } catch (_error) {
          const selection = window.getSelection();
          const range = document.createRange();
          range.selectNodeContents(code);
          selection.removeAllRanges();
          selection.addRange(range);
          try {
            copied = document.execCommand("copy");
          } catch (_fallbackError) {
            copied = false;
          }
        }
        button.textContent = copied ? "已复制" : "已选中，请复制";
        window.clearTimeout(timer);
        timer = window.setTimeout(() => {
          button.textContent = original;
        }, 2000);
      });
    });
  }

  function setupChecklists() {
    const boxes = Array.from(document.querySelectorAll("input[data-check-id]"));
    if (!boxes.length) {
      return;
    }
    let state = readJSON(STORAGE.checks, {});
    if (!state || typeof state !== "object" || Array.isArray(state)) {
      state = {};
    }
    boxes.forEach((box) => {
      box.checked = Boolean(state[box.dataset.checkId]);
      box.addEventListener("change", () => {
        state[box.dataset.checkId] = box.checked;
        writeJSON(STORAGE.checks, state);
      });
    });
  }

  function setupReadingProgress() {
    const bar = document.querySelector("#reading-progress-bar");
    if (!bar || body.dataset.kind === "home") {
      return;
    }
    const update = () => {
      const scrollable = document.documentElement.scrollHeight - window.innerHeight;
      const ratio = scrollable > 0 ? Math.min(1, Math.max(0, window.scrollY / scrollable)) : 0;
      bar.style.transform = `scaleX(${ratio})`;
    };
    window.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    update();
  }

  buildNavigation();
  buildLessonFinish();
  buildPagination();
  updateProgressUI();
  setupTheme();
  setupMobileNavigation();
  setupCodeCopy();
  setupChecklists();
  setupReadingProgress();

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") {
      return;
    }
    if (body.classList.contains("nav-open")) {
      return;
    }
    const openDetail = document.activeElement && document.activeElement.closest
      ? document.activeElement.closest("details[open] > summary")
      : null;
    if (openDetail) {
      openDetail.parentElement.open = false;
      openDetail.focus();
    }
  });

  if (body.dataset.kind === "lesson" && LESSONS.some((lesson) => lesson.id === body.dataset.page)) {
    writeString("tag-atlas:visited", body.dataset.page);
    updateResumeLink();
  }

  // A tab restored from the back/forward cache can contain stale progress or theme state.
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) {
      completed = readJSON(STORAGE.progress, []);
      if (!Array.isArray(completed)) {
        completed = [];
      }
      completed = completed.filter((id) => LESSONS.some((lesson) => lesson.id === id));
      updateProgressUI();
    }
  });
})();
