"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import styles from "./organization-setup.module.css";
import { profileTagKey } from "./setup-draft";

function cleanTag(value: string) {
  return value.replace(/\s+/g, " ").trim();
}

function searchText(value: string) {
  return profileTagKey(value).normalize("NFD").replace(/\p{Diacritic}/gu, "").replaceAll("đ", "d");
}

type TagComboboxProps = {
  id?: string;
  value: string[];
  onChange: (value: string[]) => void;
  suggestions: string[];
  suggestionsLabel: string;
  placeholder: string;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
};

export function TagCombobox({
  id, value, onChange, suggestions, suggestionsLabel, placeholder,
  "aria-invalid": invalid, "aria-describedby": description,
}: TagComboboxProps) {
  const t = useTranslations("organizationSetup");
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const activeRef = useRef<HTMLLIElement>(null);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const selected = new Set(value.map(profileTagKey));
  const search = searchText(query);
  const custom = cleanTag(query.normalize("NFC"));
  const matchingSuggestion = search && suggestions.find((suggestion) => searchText(suggestion) === search);
  const entry = matchingSuggestion || custom;
  const alreadySelected = Boolean(entry && selected.has(profileTagKey(entry)));
  const options = suggestions
    .filter((suggestion) => !selected.has(profileTagKey(suggestion)) && searchText(suggestion).includes(search))
    .map((suggestion) => ({ value: suggestion, label: suggestion }));
  if (custom && !matchingSuggestion && !alreadySelected) {
    options.push({ value: custom, label: t("addTag", { value: custom }) });
  }
  const option = open ? options[active] : undefined;
  const pendingMessage = custom ? t(alreadySelected ? "duplicateTag" : "unconfirmedTag") : "";

  useEffect(() => {
    activeRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [active]);

  useEffect(() => {
    inputRef.current?.setCustomValidity(pendingMessage);
  }, [pendingMessage]);

  function close() {
    setOpen(false);
    setActive(-1);
  }

  function choose(next: string) {
    if (selected.has(profileTagKey(next))) return;
    onChange([...value, next]);
    setQuery("");
    close();
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Escape" && (open || query)) {
      event.preventDefault();
      event.stopPropagation();
      if (open) close();
      else setQuery("");
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
      if (!options.length) return;
      const direction = event.key === "ArrowDown" ? 1 : -1;
      setActive((index) => {
        if (!open || index < 0) return direction > 0 ? 0 : options.length - 1;
        return (index + direction + options.length) % options.length;
      });
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (option) choose(option.value);
      else if (entry && !alreadySelected) choose(entry);
      else setOpen(true);
    }
  }

  return (
    <>
      <div className={styles.tagCombobox}>
        <input
          id={id}
          ref={inputRef}
          className="form-input"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={open}
          aria-controls={open ? listId : undefined}
          aria-activedescendant={option ? `${listId}-${active}` : undefined}
          aria-invalid={invalid}
          aria-describedby={description}
          autoComplete="off"
          maxLength={120}
          value={query}
          placeholder={placeholder}
          onFocus={() => setOpen(true)}
          onClick={() => setOpen(true)}
          onBlur={close}
          onInvalid={() => setOpen(true)}
          onChange={(event) => {
            setQuery(event.target.value);
            setOpen(true);
            setActive(-1);
          }}
          onKeyDown={onKeyDown}
        />
        {open && (
          <div className={styles.options}>
            <ul id={listId} role="listbox" aria-label={suggestionsLabel}>
              {options.map((item, index) => (
                <li
                  key={item.value}
                  id={`${listId}-${index}`}
                  ref={index === active ? activeRef : undefined}
                  role="option"
                  aria-selected={index === active}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => choose(item.value)}
                >
                  {item.label}
                </li>
              ))}
            </ul>
            {(alreadySelected || !options.length) && (
              <p className={styles.emptyOptions} role="status">{t(alreadySelected ? "duplicateTag" : "noTagSuggestions")}</p>
            )}
          </div>
        )}
      </div>
      {value.length > 0 && (
        <ul className={styles.tags} aria-label={t("selectedTags")}>
          {value.map((tag, index) => (
            <li key={`${tag}-${index}`} className={styles.tag}>
              <span>{tag}</span>
              <button type="button" aria-label={t("removeTag", { value: tag })} onClick={() => {
                onChange(value.filter((_, itemIndex) => itemIndex !== index));
                inputRef.current?.focus();
                close();
              }}>
                <span aria-hidden="true">×</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
