import './modal.scss'

import React from 'react'

import classNames from 'classnames'
import bem from '#/bem'
import { KEY_CODES } from '#/constants'

interface ModalPartialProps {
  children?: React.ReactNode
}

class Footer extends React.Component<ModalPartialProps> {
  render() {
    return <bem.Modal__footer>{this.props.children}</bem.Modal__footer>
  }
}

class Body extends React.Component<ModalPartialProps> {
  render() {
    return <bem.Modal__body>{this.props.children}</bem.Modal__body>
  }
}

class Tabs extends React.Component<ModalPartialProps> {
  render() {
    return <bem.Modal__tabs>{this.props.children}</bem.Modal__tabs>
  }
}

interface ModalProps {
  onClose: () => void
  open: boolean
  children: React.ReactNode
  title: string
  icon?: string
  small?: boolean
  large?: boolean
}

/**
 * A generic modal component.
 *
 * @deprecated Please use `ModalNew`.
 */
export default class Modal extends React.Component<ModalProps> {
  static Footer = Footer
  static Body = Body
  static Tabs = Tabs

  escFunctionBound = this.escFunction.bind(this)

  componentDidMount() {
    document.addEventListener('keydown', this.escFunctionBound)
  }

  componentWillUnmount() {
    document.removeEventListener('keydown', this.escFunctionBound)
  }

  escFunction(evt: KeyboardEvent) {
    if (evt.keyCode === KEY_CODES.ESC || evt.key === 'Escape') {
      this.props.onClose.call(evt)
    }
  }

  backdropClick(evt: TouchEvent) {
    if (evt.currentTarget === evt.target) {
      this.props.onClose.call(evt)
    }
  }

  renderTitle() {
    if (!this.props.title) {
      return null
    } else if (this.props.small) {
      return (
        <div>
          <bem.Modal__title>{this.props.title}</bem.Modal__title>
          <h6>{this.props.small}</h6>
        </div>
      )
    } else {
      return <bem.Modal__title>{this.props.title}</bem.Modal__title>
    }
  }

  renderClose() {
    return (
      <a className='modal__x' type='button' onClick={this.props.onClose}>
        <i className='k-icon k-icon-close' />
      </a>
    )
  }

  render() {
    return (
      <bem.Modal__backdrop onClick={this.backdropClick.bind(this)}>
        <div
          role='dialog'
          aria-label={this.props.title}
          className={classNames(
            'modal',
            this.props.open ? 'modal--open' : null,
            this.props.large ? 'modal--large' : null,
            this.props.icon ? 'modal--withicon' : null,
          )}
        >
          {this.props.icon && <i className={classNames('modal_icon', `modal_icon--${this.props.icon}`)} />}
          <bem.Modal__content>
            <bem.Modal__header>
              {this.renderTitle()}
              {this.renderClose()}
            </bem.Modal__header>
            {this.props.children}
          </bem.Modal__content>
        </div>
      </bem.Modal__backdrop>
    )
  }
}
