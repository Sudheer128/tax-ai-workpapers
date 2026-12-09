/** Shared by the root layout (server) and the theme switch (client): keep both on the same storage key. */
export const THEME_KEY = "taxai-theme";

/** Runs before first paint so a dark-mode user never sees a light flash. Only /app is themed. */
export const THEME_BOOT_SCRIPT = `(function(){try{var p=localStorage.getItem('${THEME_KEY}')||'system';var d=p==='dark'||(p==='system'&&window.matchMedia('(prefers-color-scheme: dark)').matches);if(location.pathname.indexOf('/app')===0&&d)document.documentElement.setAttribute('data-theme','dark');}catch(e){}})();`;
