import type { ComponentProps } from "react";
export function Button(props: ComponentProps<"button">) {
  return <button type="button" {...props} />;
}
export function Dialog({ onClick, ...props }: ComponentProps<"dialog">) {
  return (
    <dialog
      {...props}
      onClick={(event) => {
        onClick?.(event);
        if (
          !event.defaultPrevented &&
          (event.target === event.currentTarget ||
            (event.target as Element).closest("[data-close]"))
        ) {
          event.currentTarget.close();
          event.currentTarget.dispatchEvent(new Event("shut"));
        }
      }}
    />
  );
}
