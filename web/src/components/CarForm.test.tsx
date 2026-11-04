import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import meta from "../../../contract/meta.json";
import { EMPTY_FORM } from "../lib/form";
import type { FormState } from "../lib/form";
import type { Meta } from "../types";
import { CarForm } from "./CarForm";

const META = meta as unknown as Meta;

/** The form keeps no state of its own (the app does), so the tests supply it the same way. */
function Harness({
  onSubmit,
  busy = false,
  serverErrors,
  initial = EMPTY_FORM,
}: {
  onSubmit: (form: FormState) => void;
  busy?: boolean;
  serverErrors?: Record<string, string>;
  initial?: FormState;
}) {
  const [form, setForm] = useState(initial);
  return <CarForm meta={META} form={form} onChange={setForm} busy={busy} serverErrors={serverErrors} onSubmit={onSubmit} />;
}

describe("<CarForm>", () => {
  const user = userEvent.setup();

  async function fillValid() {
    await user.type(screen.getByLabelText("Make"), "Toyota");
    await user.type(screen.getByLabelText("Model"), "Corolla");
    await user.type(screen.getByLabelText("Model year"), "2018");
    await user.type(screen.getByLabelText("Mileage (km)"), "65000");
    await user.click(screen.getByRole("button", { name: "Auto" }));
    await user.click(screen.getByRole("button", { name: "Local" }));
    await user.type(screen.getByLabelText("City"), "Lahore");
    await user.type(screen.getByLabelText("Registered in"), "Lahore");
  }

  it("offers only the models of the chosen make", async () => {
    const { container } = render(<Harness onSubmit={vi.fn()} />);
    const options = () =>
      Array.from(container.querySelectorAll('datalist[id$="-models"] option')).map((o) => o.getAttribute("value"));
    expect(options()).toEqual([]);
    await user.type(screen.getByLabelText("Make"), "toyota");
    expect(options()).toEqual(["Corolla", "Vitz", "Yaris"]);
    await user.clear(screen.getByLabelText("Make"));
    await user.type(screen.getByLabelText("Make"), "Honda");
    expect(options()).toEqual(["City", "Civic"]);
  });

  it("blocks an incomplete submit, explains why and moves focus to the first problem", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getAllByRole("alert").length).toBeGreaterThanOrEqual(6);
    expect(screen.getByLabelText("Make")).toHaveFocus();
    expect(screen.getByLabelText("Make")).toHaveAttribute("aria-invalid", "true");
  });

  it("clears a field's error as soon as the user edits it", async () => {
    render(<Harness onSubmit={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(screen.getByText(/Enter the make/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Make"), "T");
    expect(screen.queryByText(/Enter the make/)).not.toBeInTheDocument();
  });

  it("submits the form state when everything is valid", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    await fillValid();
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0]?.[0]).toMatchObject({
      make: "Toyota",
      model_year: "2018",
      transmission: "Automatic",
      assembly: "Local",
      fuel_type: "Petrol",
    });
  });

  it("'Not registered' disables the registration field and drops its requirement", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    await fillValid();
    await user.clear(screen.getByLabelText("Registered in"));
    await user.click(screen.getByLabelText("Not registered"));
    expect(screen.getByLabelText("Registered in")).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(onSubmit).toHaveBeenCalled();
  });

  it("shows messages that came back from the server", () => {
    render(<Harness onSubmit={vi.fn()} serverErrors={{ mileage: "Input should be at least 0" }} />);
    expect(screen.getByText("Input should be at least 0")).toBeInTheDocument();
  });

  it("disables everything while an estimate is running", () => {
    render(<Harness onSubmit={vi.fn()} busy />);
    const form = screen.getByRole("form", { name: "Car details" });
    expect(within(form).getByRole("button", { name: "Estimating…" })).toBeDisabled();
    expect(screen.getByLabelText("Make")).toBeDisabled();
  });

  describe("engine type, transmission and assembly", () => {
    it("shows the four usual fuels as segments and marks the chosen one", async () => {
      render(<Harness onSubmit={vi.fn()} />);
      const group = screen.getByRole("group", { name: "Engine type" });
      expect(within(group).getByRole("button", { name: "Petrol" })).toHaveAttribute("aria-pressed", "true");
      await user.click(within(group).getByRole("button", { name: "Hybrid" }));
      expect(within(group).getByRole("button", { name: "Hybrid" })).toHaveAttribute("aria-pressed", "true");
      expect(within(group).getByRole("button", { name: "Petrol" })).toHaveAttribute("aria-pressed", "false");
    });

    it("keeps the less common fuels in an 'Other' list so electric and plug-in cars can be estimated", async () => {
      const onSubmit = vi.fn();
      render(<Harness onSubmit={onSubmit} />);
      await fillValid();
      await user.selectOptions(screen.getByLabelText("Other engine type"), "Electric");
      const group = screen.getByRole("group", { name: "Engine type" });
      expect(within(group).getByRole("button", { name: "Petrol" })).toHaveAttribute("aria-pressed", "false");
      await user.click(screen.getByRole("button", { name: "Estimate price" }));
      expect(onSubmit.mock.calls[0]?.[0]).toMatchObject({ fuel_type: "Electric" });
    });

    it("makes the user choose transmission and assembly, with no silent default", async () => {
      render(<Harness onSubmit={vi.fn()} />);
      expect(screen.getByRole("button", { name: "Auto" })).toHaveAttribute("aria-pressed", "false");
      expect(screen.getByRole("button", { name: "Local" })).toHaveAttribute("aria-pressed", "false");
      await user.click(screen.getByRole("button", { name: "Estimate price" }));
      expect(screen.getByText("Choose the transmission.")).toBeInTheDocument();
      expect(screen.getByText("Choose local or imported.")).toBeInTheDocument();
    });
  });

  it("states the model facts next to the button when the server provides them", () => {
    render(<Harness onSubmit={vi.fn()} />);
    expect(screen.getByText("typical error 5.6% · learned from 62,151 listings")).toBeInTheDocument();
  });

  it("asks for the variant but does not require it", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    expect(screen.getByLabelText("Variant (optional)")).toBeInTheDocument();
    await fillValid();
    await user.click(screen.getByRole("button", { name: "Estimate price" }));
    expect(onSubmit).toHaveBeenCalled();
  });
});
