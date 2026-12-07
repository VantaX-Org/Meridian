import Link from "next/link";
import type { ButtonHTMLAttributes, ReactNode } from "react";

export type ButtonVariant = "primary" | "secondary" | "ghost";

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  /** "aletheia" paints the button in the cobalt Aletheia tokens. */
  tone?: "aletheia";
  /** "xl" is the tall action button for a stage or a sheet footer. */
  size?: "xl";
  /** With an href the button renders as a link. */
  href?: string;
  children: ReactNode;
}

/** A button. One primary (lime action) per view; secondary and ghost for the rest. */
export function Button({ variant = "secondary", tone, size, href, children, type = "button", className, ...rest }: Props) {
  const cls = className ? `mx-btn ${className}` : "mx-btn";
  if (href && !rest.disabled) return <Link href={href} className={cls} data-variant={variant} data-tone={tone} data-size={size} title={rest.title} aria-label={rest["aria-label"]}>{children}</Link>;
  return <button type={type} className={cls} data-variant={variant} data-tone={tone} data-size={size} {...rest}>{children}</button>;
}
