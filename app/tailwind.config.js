const colors = Object.fromEntries(
  ['background', 'foreground', 'card', 'muted', 'muted-foreground', 'primary', 'primary-foreground', 'accent', 'border', 'destructive', 'destructive-foreground'].map(
    name => [name, 'color-mix(in srgb, var(--' + name + ') calc(<alpha-value> * 100%), transparent)'],
  ),
)

export default {
  content: ['./app/index.html', './app/src/**/*.{ts,tsx}'],
  darkMode: 'class',
  theme: { extend: { colors } },
}
