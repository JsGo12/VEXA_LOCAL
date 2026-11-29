// Tema claro u oscuro. Se carga en <head> (sin defer) para aplicar el tema antes de dibujar la página
// y evitar un destello. La elección se guarda solo en este navegador.
(() => {
  const KEY = 'vexa-theme';
  const read = () => { try { return localStorage.getItem(KEY); } catch (_) { return null; } };
  const save = value => { try { localStorage.setItem(KEY, value); } catch (_) { /* modo privado: no se recuerda */ } };
  const apply = theme => {
    document.documentElement.dataset.theme = theme === 'light' ? 'light' : 'dark';
    document.querySelectorAll('[data-theme-toggle]').forEach(button => {
      const light = document.documentElement.dataset.theme === 'light';
      button.setAttribute('aria-pressed', light ? 'true' : 'false');
      button.title = light ? 'Cambiar a tema oscuro' : 'Cambiar a tema claro';
      const icon = button.querySelector('[data-theme-icon]');
      if (icon) icon.textContent = light ? '☾' : '☀';
    });
  };
  // Animación del cambio: un círculo crece desde el botón y descubre el tema nuevo (View Transitions).
  // Sin esa API, los colores cambian con una transición suave; con "reducir movimiento", sin animación.
  const animate = (button, change) => {
    const root = document.documentElement;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { change(); return; }
    const icon = button.querySelector('[data-theme-icon]');
    if (icon) {
      icon.classList.remove('is-turning');
      void icon.offsetWidth;                     // reinicia la animación del ícono si se pulsa seguido
      icon.classList.add('is-turning');
    }
    if (!document.startViewTransition) {
      root.classList.add('theme-fading');
      change();
      setTimeout(() => root.classList.remove('theme-fading'), 450);
      return;
    }
    const box = button.getBoundingClientRect();
    const x = box.left + box.width / 2, y = box.top + box.height / 2;
    root.style.setProperty('--theme-x', `${x}px`);
    root.style.setProperty('--theme-y', `${y}px`);
    root.style.setProperty('--theme-r', `${Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y))}px`);
    document.startViewTransition(change);
  };

  apply(read());
  document.addEventListener('DOMContentLoaded', () => {
    apply(document.documentElement.dataset.theme);
    document.querySelectorAll('[data-theme-toggle]').forEach(button => button.addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
      save(next);
      animate(button, () => apply(next));
    }));
  });
})();
