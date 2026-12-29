import { Check, Pencil, X } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import "./PageHeader.css";

export type PageHeaderEdit = {
  onSave: (title: string) => void | Promise<void>;
  label?: string;
  disabled?: boolean;
  saving?: boolean;
};

type PageHeaderProps = {
  breadcrumb?: ReactNode;
  title: string;
  description?: ReactNode;
  right?: ReactNode;
  edit?: PageHeaderEdit;
};

export function PageHeader({
  breadcrumb,
  title,
  description,
  right,
  edit,
}: PageHeaderProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(title);

  function beginEditing() {
    setDraft(title);
    setEditing(true);
  }

  function cancelEditing() {
    setDraft(title);
    setEditing(false);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const nextTitle = draft.trim();
    if (!edit || !nextTitle || nextTitle === title) {
      if (nextTitle === title) setEditing(false);
      return;
    }
    await edit.onSave(nextTitle);
    setEditing(false);
  }

  return (
    <header className="ng-page-header">
      <div className="ng-page-header__copy">
        {breadcrumb && <div className="ng-page-header__breadcrumb">{breadcrumb}</div>}
        {editing && edit ? (
          <form className="ng-page-header__title-edit" onSubmit={submit}>
            <label className="ng-page-header__title-label">
              <span>{edit.label ?? "Title"}</span>
              <input
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                autoFocus
                disabled={edit.saving}
              />
            </label>
            <button
              className="ng-btn ng-btn--primary"
              type="submit"
              disabled={!draft.trim() || edit.saving}
              aria-label="Save title"
            >
              <Check size={15} aria-hidden="true" />
            </button>
            <button
              className="ng-btn ng-btn--ghost"
              type="button"
              onClick={cancelEditing}
              disabled={edit.saving}
              aria-label="Cancel title edit"
            >
              <X size={15} aria-hidden="true" />
            </button>
          </form>
        ) : (
          <div className="ng-page-header__title-row">
            <h1>{title}</h1>
            {edit && (
              <button
                className="ng-btn ng-btn--ghost ng-page-header__edit"
                type="button"
                onClick={beginEditing}
                disabled={edit.disabled}
                aria-label={`Edit ${edit.label?.toLowerCase() ?? "title"}`}
              >
                <Pencil size={15} aria-hidden="true" />
              </button>
            )}
          </div>
        )}
        {description && <p className="ng-page-header__description">{description}</p>}
      </div>
      {right && <div className="ng-page-header__right">{right}</div>}
    </header>
  );
}
