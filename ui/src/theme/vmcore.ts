import {defineTheme} from '@astryxdesign/core/theme';
import {neutralTheme} from '@astryxdesign/theme-neutral';

/* A dense infrastructure console: one blue for actions, cool greys, small radii, compact type. */
export const vmcoreTheme = defineTheme({
  name: 'vmcore',
  extends: neutralTheme,
  typography: {scale: {base: 14, ratio: 1.15}, body: {family: 'system-ui', fallbacks: '-apple-system, "Segoe UI", Roboto, sans-serif'}},
  radius: {base: 3, multiplier: 1},
  tokens: {
    '--color-accent': ['#1757c2', '#5b9bff'],
    '--color-on-accent': ['#ffffff', '#08111f'],
    '--color-text-accent': ['#1757c2', '#7fb0ff'],
    '--color-background-body': ['#f4f5f7', '#0f1216'],
    '--color-background-surface': ['#ffffff', '#161a20'],
    '--focus-outline-color': 'var(--color-accent)',
  },
  components: {
    'table-header-cell': {base: {fontWeight: 'var(--font-weight-medium)', color: 'var(--color-text-secondary)', fontSize: 'var(--font-size-sm)'}},
    'side-nav': {base: {backgroundColor: 'var(--color-background-surface)'}},
    'side-nav-item': {selected: {boxShadow: 'inset 3px 0 0 var(--color-accent)'}},
  },
});
