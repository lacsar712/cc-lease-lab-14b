let 规缓存 = {};

async function 加载规() {
  规缓存 = await 租约台.getJSON('/api/租账规');
  const box = document.getElementById('规表单');
  box.innerHTML = '<h2>当前规约</h2>';
  for (const [k, v] of Object.entries(规缓存)) {
    const wrap = document.createElement('div');
    wrap.className = '表单行';
    wrap.innerHTML =
      '<div class="项"><label>' + 租约台.安全文本(k) + '</label>' +
      '<input data-key="' + 租约台.安全文本(k) + '" value="' + 租约台.安全文本(v) + '"/></div>';
    box.appendChild(wrap);
  }
}

async function 加载配额() {
  const rows = await 租约台.getJSON('/api/配额');
  const tb = document.getElementById('配额表');
  tb.innerHTML = '';
  for (const r of rows) {
    const tr = document.createElement('tr');
    tr.innerHTML =
      '<td>' + 租约台.安全文本(r.租户) + '</td>' +
      '<td>' + 租约台.安全文本(r.配额 == null ? '未设' : r.配额) + '</td>' +
      '<td>' + 租约台.安全文本(r.生效数) + '</td>' +
      '<td>' + 租约台.安全文本(r.拒收数) + '</td>' +
      '<td>' + (r.已满 ? '<span class="徽章 已回收">配额已满</span>' : '<span class="徽章 已续约">可申领</span>') + '</td>';
    tb.appendChild(tr);
  }
}

document.getElementById('保存规').onclick = async () => {
  const msg = document.getElementById('规消息');
  const body = {};
  document.querySelectorAll('#规表单 input[data-key]').forEach((inp) => {
    body[inp.dataset.key] = inp.value;
  });
  try {
    await 租约台.postJSON('/api/租账规', body);
    msg.textContent = '已保存';
    await 加载规();
  } catch (e) {
    msg.textContent = e.message;
  }
};

document.getElementById('保存配额').onclick = async () => {
  const msg = document.getElementById('配额消息');
  try {
    await 租约台.postJSON('/api/配额', {
      租户: document.getElementById('配额租户').value,
      配额: Number(document.getElementById('配额值').value),
    });
    msg.textContent = '配额已保存';
    await 加载配额();
  } catch (e) {
    msg.textContent = e.message;
  }
};

加载规();
加载配额();
