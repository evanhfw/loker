(() => {
  const loading = document.getElementById('jobs-loading');
  const results = document.getElementById('job-results');
  const form = document.querySelector('[data-jobs-form]');
  const show = () => {
    if (!loading) return;
    loading.textContent = 'Loading verified jobs…';
    loading.classList.remove('hidden');
    loading.classList.add('flex');
    if (results) results.setAttribute('aria-busy', 'true');
  };
  if (form) form.addEventListener('submit', show);
  document.querySelectorAll('[data-pagination] a').forEach((link) => {
    link.addEventListener('click', show);
  });
  window.addEventListener('pageshow', () => {
    if (!loading) return;
    loading.textContent = '';
    loading.classList.add('hidden');
    loading.classList.remove('flex');
    if (results) results.removeAttribute('aria-busy');
  });
})();
