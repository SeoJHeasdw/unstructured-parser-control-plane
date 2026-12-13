import type { ReactNode } from 'react';

type PageHeaderProps = {
  title: ReactNode;
  titleId?: string;
  description?: ReactNode;
  navigation?: ReactNode;
  actions?: ReactNode;
};

export function PageHeader({title, titleId, description, navigation, actions}: PageHeaderProps) {
  return <header className={'page-header' + (navigation ? ' has-navigation' : '')}>
    <div className="page-heading">
      <h1 id={titleId} tabIndex={-1}>{title}</h1>
      {navigation}
      {actions && <div className="page-actions">{actions}</div>}
    </div>
    {description && <p className="page-description">{description}</p>}
  </header>;
}
