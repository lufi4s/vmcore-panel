import {defineTheme} from '@astryxdesign/core/theme';
import {neutralTheme} from '@astryxdesign/theme-neutral';
import {icons} from './icons.jsx';

/* A hosting console: charcoal top bar, white panels on a grey page, one cobalt for actions.
   Figures and commands are set in the mono face. Fonts are bundled (see main.jsx). */
export const vmcoreTheme = defineTheme({
  name: 'vmcore',
  extends: neutralTheme,
  icons,
  typography: {
    scale: {base: 14, ratio: 1.15},
    body: {family: 'IBM Plex Sans', fallbacks: 'system-ui, sans-serif'},
    heading: {family: 'IBM Plex Sans', fallbacks: 'system-ui, sans-serif'},
    code: {family: 'IBM Plex Mono', fallbacks: 'ui-monospace, monospace'},
  },
  radius: {base: 2, multiplier: 1},
  tokens: {
    '--color-accent': ['#1d63c4', '#6aa6f8'],
    '--color-on-accent': ['#ffffff', '#08111f'],
    '--color-text-accent': ['#1d63c4', '#86b7fa'],
    '--color-background-body': ['#f4f5f6', '#131518'],
    '--color-background-surface': ['#ffffff', '#1b1e22'],
    '--color-background-card': ['#ffffff', '#1b1e22'],
    '--focus-outline-color': 'var(--color-accent)',
    // graph lines: checked for colour blindness and contrast on both surfaces
    '--vm-series-1': ['#1d63c4', '#3987e5'],
    '--vm-series-2': ['#d2641e', '#d95926'],
  },
  components: {
    'top-nav': {base: {backgroundColor: '#2f343b', fontVariantNumeric: 'normal'}},
    'table-header-cell': {base: {fontWeight: 'var(--font-weight-medium)', color: 'var(--color-text-secondary)', fontSize: 'var(--font-size-sm)', backgroundColor: 'var(--color-background-body)'}},
    'table-cell': {base: {fontVariantNumeric: 'tabular-nums'}},
    icon: {base: {strokeWidth: '1.5'}},
  },
});
