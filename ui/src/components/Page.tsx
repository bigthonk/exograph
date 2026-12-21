import { useEffect, type ReactNode } from 'react';

/** A view's frame: its title (also the document's), a line under it, and its content. */
export function Page({
  title,
  description,
  actions,
  children,
  wide = false,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  /** Use the whole width, as the atlas does. */
  wide?: boolean;
}) {
  useEffect(() => {
    document.title = `${title} · Exograph`;
  }, [title]);
  return (
    <div className={`mx-auto w-full px-6 py-7 lg:px-10 ${wide ? '' : 'max-w-5xl'}`}>
      <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold tracking-tight text-fg">{title}</h1>
          {description ? <p className="mt-1 text-sm text-fg-muted">{description}</p> : null}
        </div>
        {actions ? <div className="flex items-center gap-2">{actions}</div> : null}
      </header>
      {children}
    </div>
  );
}
