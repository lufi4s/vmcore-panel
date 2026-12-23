import {defineTheme} from '@astryxdesign/core/theme';
import {neutralTheme} from '@astryxdesign/theme-neutral';
import {icons} from './icons.jsx';

/* A hosting console after the classic cloud-manager layout: charcoal top bar, white panels on a grey page,
   blue text for actions, round status marks.
   Figures and commands are set in the mono face. Fonts are bundled (see main.jsx). */
export const vmcoreTheme = defineTheme({
  name: 'vmcore',
  extends: neutralTheme,
  icons,
  typography: {
    scale: {base: 14, ratio: 1.15},
    body: {family: 'Lato', fallbacks: 'system-ui, sans-serif'},
    heading: {family: 'Lato', fallbacks: 'system-ui, sans-serif'},
    code: {family: 'IBM Plex Mono', fallbacks: 'ui-monospace, monospace'},
  },
  radius: {base: 2, multiplier: 1},
  tokens: {
    '--color-accent': ['#2a72c3', '#6aa6f8'],
    '--color-on-accent': ['#ffffff', '#08111f'],
    '--color-text-accent': ['#2a72c3', '#86b7fa'],
    '--color-background-body': ['#f4f5f6', '#131518'],
    '--color-background-surface': ['#ffffff', '#1b1e22'],
    '--color-background-card': ['#ffffff', '#1b1e22'],
    '--focus-outline-color': 'var(--color-accent)',
    // graph lines: checked for colour blindness and contrast on both surfaces
    '--vm-blue': ['#2b78d0', '#3987e5'],
    '--vm-violet': ['#7a5af8', '#9085e9'],
    '--vm-green': ['#1f9d55', '#199e70'],
    '--vm-orange': ['#e07b00', '#d95926'],
  },
  components: {
    'top-nav': {base: {backgroundColor: '#3a3f46', fontVariantNumeric: 'normal'}},
    'top-nav-item': {base: {color: '#ffffff'}},
    'top-nav-menu': {base: {color: '#ffffff'}},
    tab: {base: {color: 'var(--color-text-accent)'}, selected: {color: 'var(--color-text-primary)'}},
    button: {'variant:ghost': {color: 'var(--color-text-accent)'}},
    'status-dot': {
      base: {width: '12px', height: '12px'},
      'variant:success': {backgroundColor: '#17cf73'},
      'variant:warning': {backgroundColor: '#ffb31a'},
      'variant:neutral': {backgroundColor: '#c9ccd1'},
    },
    'table-header-cell': {base: {borderInlineEnd: '1px solid var(--color-border)', fontWeight: 'var(--font-weight-medium)', color: 'var(--color-text-secondary)', fontSize: 'var(--font-size-sm)', backgroundColor: 'var(--color-background-body)'}},
    'table-cell': {base: {fontVariantNumeric: 'tabular-nums'}},
    icon: {base: {strokeWidth: '1.5'}},
  },
});
