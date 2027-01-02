const search = document.querySelector('#search');
const complete = document.querySelector('#complete');
const count = document.querySelector('#count');
const rows = Array.from(document.querySelectorAll('tbody tr'));
function filterRows() {
  const query = search.value.trim().toLowerCase();
  let shown = 0;
  for (const row of rows) {
    const repo = row.querySelector('th').textContent.toLowerCase();
    row.hidden = !repo.includes(query) || (complete.checked && row.dataset.complete !== 'true');
    if (!row.hidden) shown++;
  }
  count.textContent = `${shown} of ${rows.length} repositories`;
}
search.addEventListener('input', filterRows);
complete.addEventListener('change', filterRows);
