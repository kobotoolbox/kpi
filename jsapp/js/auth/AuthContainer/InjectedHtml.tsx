import { Typography, type TypographyProps } from '@mantine/core'
import cx from 'classnames'
import styles from './InjectedHtml.module.scss'

export interface InjectedHtmlProps extends Omit<TypographyProps, 'children'> {
  /** Django Admin's HTML rendered from markdown. We assume it is already sanitized. */
  html: string
  /** Set when the HTML's own `h1` is the card title, so it gets `AuthTitle`'s size. */
  hasCardTitle?: boolean
}

/** Renders HTML in Mantine `Typography`. */
export default function InjectedHtml({ html, hasCardTitle, className, ...props }: InjectedHtmlProps) {
  return (
    <Typography
      {...props}
      className={cx(styles.root, { [styles.cardTitle]: hasCardTitle }, className)}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  )
}
