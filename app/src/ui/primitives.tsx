import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from 'react'

type Variant = 'default' | 'outline' | 'ghost' | 'secondary' | 'destructive'
const variants: Record<Variant, string> = {
  default: 'bg-primary text-primary-foreground',
  outline: 'border border-border bg-card text-foreground',
  ghost: 'text-foreground',
  secondary: 'bg-muted text-foreground',
  destructive: 'bg-destructive text-destructive-foreground',
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant
  size?: 'default' | 'icon' | 'sm'
}

export function Button({ variant = 'default', size = 'default', className = '', ...props }: ButtonProps) {
  const sizeClass = { default: 'h-9 px-3', icon: 'h-8 w-8', sm: 'h-8 px-3' }[size]
  const recipe = variant === 'default' ? 'primary' : variant === 'destructive' ? 'danger' : variant
  return <button type="button" className={`fui-button fui-button-${recipe} fui-button-${size} inline-flex items-center justify-center rounded-md text-sm font-medium hover:opacity-85 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 ${variants[variant]} ${sizeClass} ${className}`} {...props} />
}

export function Badge({ variant = 'secondary', className = '', ...props }: HTMLAttributes<HTMLSpanElement> & { variant?: Variant }) {
  return <span className={`inline-flex rounded-full px-2 py-1 text-xs ${variants[variant]} ${className}`} {...props} />
}

export function Card({ className = '', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={`fui-card rounded-lg border border-border bg-card ${className}`} {...props} />
}

export function CardHeader({ className = '', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={`flex flex-col gap-1 p-4 ${className}`} {...props} />
}

export function CardTitle({ className = '', ...props }: HTMLAttributes<HTMLHeadingElement>) {
  return <h3 className={`font-semibold ${className}`} {...props} />
}

export function CardContent({ className = '', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={`p-4 pt-0 ${className}`} {...props} />
}

export function ScrollArea({ className = '', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={`overflow-auto ${className}`} {...props} />
}

export function AppHeader({ icon, title, subtitle, actions, className = '' }: {
  icon: ReactNode; title: string; subtitle?: ReactNode; actions?: ReactNode; className?: string
}) {
  return <header className={`flex items-center justify-between gap-3 ${className}`}>
    <div className="flex items-center gap-2">{icon}<div><h1 className="font-semibold">{title}</h1>{subtitle}</div></div>
    <div className="flex flex-wrap items-center justify-end gap-2">{actions}</div>
  </header>
}

export function ErrorState({ appName, icon, title, description }: { appName: string; icon: ReactNode; title: string; description: string }) {
  return <main className="grid h-screen place-items-center bg-background text-foreground"><div role="alert" className="max-w-lg p-6">
    {icon}<p>{appName}</p><h1 className="text-xl font-semibold">{title}</h1><p>{description}</p>
  </div></main>
}

export function LoadingState({ appName, icon }: { appName: string; icon: ReactNode }) {
  return <main className="grid h-screen place-items-center bg-background text-foreground"><div role="status">{icon}Loading {appName}…</div></main>
}
