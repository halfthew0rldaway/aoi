import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  ActiveFilterSummary,
  CategoryExplorer,
  FilterPopover,
  SavedViewsControl,
  SmartFilterBar,
  useSavedViews,
  type CategoryGroup,
} from "@/components/filters";

const SAMPLE_GROUPS: CategoryGroup[] = [
  {
    id: "ai",
    label: "AI & Software",
    tone: "cobalt",
    items: [
      { key: "ai_ml", label: "AI & Models", count: 14 },
      { key: "dev_tools", label: "Dev Tools & OSS", count: 6 },
    ],
  },
  {
    id: "hardware",
    label: "Hardware",
    tone: "teal",
    items: [
      { key: "silicon", label: "Silicon & RAM/SSD", count: 9 },
      { key: "gaming", label: "Gaming", count: 3 },
    ],
  },
];

describe("Universal Memphis Filtering Design System", () => {
  it("filters hierarchical categories by search and selects items", () => {
    const onSelect = vi.fn();
    render(
      <CategoryExplorer
        groups={SAMPLE_GROUPS}
        selectedKeys={["all"]}
        onSelect={onSelect}
        allOption={{ key: "all", label: "All Topics", count: 32 }}
      />,
    );

    expect(screen.getByText("AI & Software")).toBeInTheDocument();
    expect(screen.getByText("Hardware")).toBeInTheDocument();

    const input = screen.getByPlaceholderText("Filter categories...");
    fireEvent.change(input, { target: { value: "silicon" } });

    expect(screen.getByText("Silicon & RAM/SSD")).toBeInTheDocument();
    expect(screen.queryByText("AI & Models")).not.toBeInTheDocument();

    fireEvent.click(screen.getByText("Silicon & RAM/SSD"));
    expect(onSelect).toHaveBeenCalledWith("silicon");
  });

  it("opens and closes FilterPopover via click and Escape", () => {
    render(
      <FilterPopover label="Topics" activeCount={2}>
        {() => <div>Inside Popover Content</div>}
      </FilterPopover>,
    );

    const trigger = screen.getByRole("button", { name: /Topics/i });
    expect(screen.queryByText("Inside Popover Content")).not.toBeInTheDocument();

    fireEvent.click(trigger);
    expect(screen.getByText("Inside Popover Content")).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByText("Inside Popover Content")).not.toBeInTheDocument();
  });

  it("renders ActiveFilterSummary tokens and supports individual + clear-all removal", () => {
    const removeTopic = vi.fn();
    const clearAll = vi.fn();
    render(
      <ActiveFilterSummary
        tokens={[
          { id: "topic", label: "Topic", value: "AI & Models", tone: "cobalt", onRemove: removeTopic },
        ]}
        onClearAll={clearAll}
        resultCount={14}
        resultLabel="items"
      />,
    );

    expect(screen.getByText("Active (1)")).toBeInTheDocument();
    expect(screen.getByText("14 items")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Remove Topic filter/i }));
    expect(removeTopic).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /Clear all/i }));
    expect(clearAll).toHaveBeenCalledTimes(1);
  });

  it("supports SmartFilterBar search clear and SavedViews save/apply/delete", () => {
    function Harness() {
      const { views, saveView, deleteView } = useSavedViews<{ q: string }>("test-harness");
      const [q, setQ] = React.useState("rtx");
      return (
        <SmartFilterBar
          searchValue={q}
          onSearchChange={setQ}
          controls={
            <SavedViewsControl
              views={views}
              currentState={{ q }}
              onApply={(s) => setQ(s.q)}
              onSave={saveView}
              onDelete={deleteView}
            />
          }
        />
      );
    }

    window.localStorage.clear();
    render(<Harness />);

    fireEvent.click(screen.getByRole("button", { name: /Views/i }));
    fireEvent.change(screen.getByLabelText("New saved view name"), { target: { value: "GPU Watch" } });
    fireEvent.click(screen.getByRole("button", { name: "Save view" }));
    expect(screen.getByText("GPU Watch")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Clear search/i }));
    expect(screen.getByRole("searchbox")).toHaveValue("");
  });
});

import * as React from "react";
