import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct WorkbenchEditor: View {
    @ObservedObject var model: WorkspaceModel
    @State private var tab = "results"
    @State private var sampleSearch = ""
    @State private var draft: [String: String] = [:]
    @State private var step: [String: String] = [:]
    @State private var creating = false
    @State private var deletingSample = false
    @State private var parameter = ""
    @State private var condition = "temperature_k"
    @State private var recipe = ""
    @State private var selectedRow: Int?
    @State private var confirmApply = false
    @State private var samples: [SampleDraft] = []
    @State private var selectedSample: UUID?
    @State private var applyDefaults = false

    var body: some View {
        if let workbench = model.workspace.workbench {
            VStack(spacing: 0) {
                HStack(spacing: 12) {
                    Text("Analysis Workbench").font(MDSTypography.sectionTitle).accessibilityAddTraits(.isHeader)
                    Spacer()
                    if workbench.busy {
                        ProgressView().controlSize(.small)
                        Button("Stop") { model.run("workbench_stop") }.disabled(model.busy)
                    }
                    Button("Done") { model.run("workbench_close") }.disabled(workbench.busy || model.busy)
                }
                .padding(16)
                HSplitView {
                    navigator(workbench)
                        .frame(minWidth: 185, idealWidth: 250, maxWidth: 345)
                    VStack(spacing: 12) {
                        Picker("Workbench View", selection: $tab) {
                            Text("Dashboard").tag("dashboard")
                            Text("Results").tag("results")
                            Text("Recipe").tag("recipe")
                            Text("Samples").tag("samples")
                            Text("History").tag("history")
                        }
                        .pickerStyle(.segmented).labelsHidden().frame(maxWidth: 550)
                        switch tab {
                        case "dashboard": dashboard(workbench)
                        case "recipe": recipeEditor(workbench)
                        case "samples": sampleRegistry(workbench)
                        case "history": processingHistory(workbench)
                        default: results(workbench)
                        }
                    }
                    .padding(16)
                    .frame(minWidth: 620, maxWidth: .infinity, maxHeight: .infinity)
                    .layoutPriority(1)
                }
                .disabled(workbench.busy || model.busy)
            }
            .frame(minWidth: 830, idealWidth: 1050, minHeight: 570, idealHeight: 700)
            .background(Color(nsColor: .windowBackgroundColor))
            .onAppear { load(workbench) }
            .onChange(of: workbench.recipe) { _, value in recipe = value }
            .onChange(of: workbench.parameters) { _, choices in
                if !choices.contains(parameter) { parameter = choices.first ?? "" }
            }
            .task(id: workbench.busy && model.error == nil) {
                while !Task.isCancelled && model.workspace.workbench?.busy == true && model.error == nil {
                    try? await Task.sleep(for: .milliseconds(400))
                    if !Task.isCancelled { model.run("workbench_poll") }
                }
            }
            .confirmationDialog("Apply Recipe to Selected Datasets?", isPresented: $confirmApply) {
                Button("Apply Recipe") { submit("apply") }
            } message: {
                Text("\(workbench.selected.count) datasets selected")
            }
            .alert("Analysis Workbench", isPresented: Binding(
                get: { model.error != nil }, set: { if !$0 { model.error = nil } }
            )) { Button("OK", role: .cancel) { model.error = nil } } message: { Text(model.error ?? "") }
        }
    }

    @ViewBuilder
    private func dashboard(_ state: WorkbenchState) -> some View {
        if let sample = state.dashboard {
            HSplitView {
                VStack {
                    TextField("Search samples", text: $sampleSearch)
                    List(state.samples.filter { sampleSearch.isEmpty || $0.id.localizedCaseInsensitiveContains(sampleSearch) }, id: \.id) { entry in
                        Button(entry.id) {
                            creating = false
                            step = [:]
                            draft = [:]
                            model.run("workbench_dashboard_view", ["key": entry.id])
                        }.buttonStyle(.plain)
                    }
                    Button("New Sample") { creating = true; draft = [:]; step = [:] }
                    HStack {
                        Button("Duplicate") {
                            var n = 2
                            while state.samples.contains(where: { $0.id == sample.id + "-" + String(n) }) { n += 1 }
                            draft = [:]
                            step = [:]
                            model.run("workbench_dashboard_duplicate", ["key": sample.id, "id": sample.id + "-" + String(n)])
                        }
                        Button(role: .destructive) { deletingSample = true } label: { Image(systemName: "trash") }
                            .accessibilityLabel("Delete sample")
                    }
                    .disabled(creating || sample.id.isEmpty)
                    .confirmationDialog("Delete sample and unlink its measurements?", isPresented: $deletingSample) {
                        Button("Delete " + sample.id, role: .destructive) {
                            draft = [:]
                            step = [:]
                            model.run("workbench_dashboard_delete", ["key": sample.id])
                        }
                        Button("Cancel", role: .cancel) {}
                    }
                }.frame(minWidth: 130, idealWidth: 165)
                VStack(alignment: .leading) {
                    Text(creating ? "New Sample" : sample.id).font(MDSTypography.sectionTitle)
                    TabView {
                        ScrollView {
                            if !creating, let image = model.workbenchPreview {
                                AnalysisPreview(model: model, image: image, info: model.workbenchPlotInfo).frame(height: 200)
                            }
                            Grid(alignment: .leading) {
                                ForEach(sample.fieldOrder, id: \.self) { key in
                                    GridRow {
                                        Text(key)
                                        TextField(key, text: Binding(get: {
                                            draft[key] ?? (creating ? "" : sample.fields[key] ?? "")
                                        }, set: { draft[key] = $0 }))
                                    }
                                }
                            }
                            Button("Save Sample") {
                                let fields = creating ? draft : sample.fields.merging(draft) { _, new in new }
                                model.run("workbench_dashboard_save", ["key": creating ? "" : sample.id, "fields": fields])
                                creating = false
                            }.disabled((draft["id"] ?? (creating ? "" : sample.id)).isEmpty)
                        }.tabItem { Text("Overview") }
                        VStack {
                            List(sample.measurements, id: \.self) { Text($0) }
                            HStack {
                                Button("Link") { model.run("workbench_dashboard_link", ["key": sample.id]) }
                                Button("Unlink") { model.run("workbench_dashboard_unlink", ["key": sample.id]) }
                                Button("Graph Editor") { model.run("workbench_dashboard_graph", ["key": sample.id]) }
                            }.disabled(creating || sample.id.isEmpty)
                        }.tabItem { Text("Measurements") }
                        List(sample.structure, id: \.self) { Text($0) }.tabItem { Text("Structure") }
                        List(sample.properties, id: \.self) { Text($0).textSelection(.enabled) }.tabItem { Text("Properties") }
                        ScrollView {
                            ForEach(sample.synthesis, id: \.self) { Text($0) }
                            ForEach(sample.stepOrder, id: \.self) { key in
                                TextField(key, text: Binding(get: { step[key] ?? "" }, set: { step[key] = $0 }))
                            }
                            Button("Add Step") {
                                model.run("workbench_dashboard_step", ["key": sample.id, "fields": step])
                            }.disabled(creating || sample.id.isEmpty || step.isEmpty)
                        }.tabItem { Text("Synthesis") }
                        List(sample.history, id: \.self) { Text($0) }.tabItem { Text("History") }
                    }
                }.padding(.leading)
            }
        }
    }

    private func navigator(_ workbench: WorkbenchState) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            Text("Datasets").font(MDSTypography.sectionTitle).padding(.horizontal, 12)
            List(workbench.datasets) { item in
                Toggle(isOn: Binding(get: { workbench.selected.contains(item.id) }, set: { selected in
                    var ids = Set(workbench.selected)
                    if selected { ids.insert(item.id) } else { ids.remove(item.id) }
                    model.run("workbench_scope", ["ids": ids.sorted()])
                })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(item.name).lineLimit(1).help(item.name)
                        if let detail = item.detail { Text(detail).font(.caption2).foregroundStyle(.secondary) }
                    }
                }
                .toggleStyle(.checkbox)
            }
            .listStyle(.sidebar)
            HStack {
                Button("Select All") { model.run("workbench_scope", ["ids": workbench.datasets.map(\.id)]) }
                Button("Clear Selection") { model.run("workbench_scope", ["ids": [String]()]) }
            }
            .padding(.horizontal, 12)
        }
        .padding(.vertical, 14)
        .background(Color(nsColor: .controlBackgroundColor))
    }

    private func results(_ workbench: WorkbenchState) -> some View {
        VStack(alignment: .leading, spacing: 11) {
            Toggle("Include Stale Results", isOn: Binding(get: { workbench.includeStale }, set: {
                model.run("workbench_scope", ["includeStale": $0])
            }))
            Table(workbench.rows, selection: $selectedRow) {
                TableColumn("Dataset", value: \.dataset)
                TableColumn("Method", value: \.method)
                TableColumn("Parameter", value: \.parameter)
                TableColumn("Value", value: \.value)
                TableColumn("Std. Error", value: \.standard_error)
                TableColumn("Unit", value: \.unit)
                TableColumn("Status", value: \.status)
            }
            if let item = workbench.rows.first(where: { $0.id == selectedRow }) {
                VStack(alignment: .leading, spacing: 4) {
                    if !item.sample.isEmpty { Text("Sample: \(item.sample)") }
                    Text(item.conditions)
                    if !item.input_sha256.isEmpty { Text("Source Checksum: \(item.input_sha256)") }
                }
                .font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
            HStack {
                Button("Copy Table") { copy(workbench.rows) }
                Button("Export CSV…") {
                    if let path = model.destination(suffix: "csv") { model.run("workbench_export", ["path": path]) }
                }
            }
            .disabled(workbench.rows.isEmpty)
            Divider()
            HStack {
                Picker("Parameter", selection: $parameter) {
                    if workbench.parameters.isEmpty { Text("None").tag("") }
                    ForEach(workbench.parameters, id: \.self) { Text($0).tag($0) }
                }
                TextField("Metadata Field", text: $condition)
                Button("Create Comparison Graph") {
                    if !model.workspace.hasGraph || model.mayReplace() {
                        model.run("workbench_compare", ["parameter": parameter, "condition": condition])
                    }
                }
                .disabled(parameter.isEmpty || condition.isEmpty)
            }
        }
    }

    private func recipeEditor(_ workbench: WorkbenchState) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Button("Capture Processing Steps") { model.run("workbench_capture") }.disabled(workbench.selected.isEmpty)
                Button("Load Recipe…") { loadRecipe() }
                Button("Save Recipe…") {
                    if let path = model.destination(suffix: "mdsr") { submit("save", values: ["path": path]) }
                }
                .disabled(recipe.isEmpty)
            }
            TextEditor(text: $recipe).font(MDSTypography.code)
                .accessibilityLabel("Analysis Recipe")
                .border(Color(nsColor: .separatorColor))
            HStack {
                Button("Check Selected Datasets") { submit("inspect") }
                Button("Preview Result") { submit("preview") }
                Spacer()
                Button("Apply Recipe…") { confirmApply = true }.buttonStyle(.borderedProminent)
            }
            .disabled(recipe.isEmpty || workbench.selected.isEmpty)
            if !workbench.messages.isEmpty {
                ScrollView {
                    Text(workbench.messages.joined(separator: "\n"))
                        .font(.caption).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 75)
            }
            if let preview = model.workbenchPreview {
                AnalysisPreview(model: model, image: preview, info: model.workbenchPlotInfo)
                    .frame(maxWidth: .infinity, maxHeight: 245)
                    .accessibilityLabel("Recipe Figure Preview")
            }
        }
    }

    private func load(_ state: WorkbenchState) {
        recipe = state.recipe
        parameter = state.parameters.first ?? ""
        samples = state.samples.map { SampleDraft(value: $0) }
        selectedSample = samples.first?.id
    }

    private func sampleRegistry(_ workbench: WorkbenchState) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HSplitView {
                List(selection: $selectedSample) {
                    ForEach(samples) { sample in
                        Text(sample.value.id.isEmpty ? String(localized: "New Sample") : sample.value.id)
                            .tag(sample.id)
                    }
                }
                .frame(minWidth: 150, idealWidth: 190, maxWidth: 250)
                if let index = samples.firstIndex(where: { $0.id == selectedSample }) {
                    Form {
                        TextField("Sample ID", text: $samples[index].value.id)
                        TextField("Formula", text: $samples[index].value.formula)
                        TextField("Mass (mg)", text: $samples[index].value.mass_mg)
                        TextField("Width (mm)", text: $samples[index].value.width_mm)
                        TextField("Thickness (mm)", text: $samples[index].value.thickness_mm)
                        TextField("Contact Length (mm)", text: $samples[index].value.contact_length_mm)
                        TextField("Notes", text: $samples[index].value.notes)
                        LabeledContent("Conditions JSON") {
                            TextEditor(text: $samples[index].value.conditions)
                                .font(MDSTypography.code)
                                .frame(minHeight: 65)
                        }
                    }
                    .formStyle(.grouped)
                    .frame(maxWidth: .infinity)
                }
            }
            HStack {
                Button("Add Sample", systemImage: "plus") {
                    let sample = SampleDraft(value: WorkbenchSample())
                    samples.append(sample)
                    selectedSample = sample.id
                }
                Button("Remove Sample", systemImage: "minus") {
                    samples.removeAll { $0.id == selectedSample }
                    selectedSample = samples.first?.id
                }
                .disabled(selectedSample == nil)
                Spacer()
                Button("Save Registry") { saveSamples(link: false) }
                Button("Link Selected Sample") { saveSamples(link: true) }
                    .buttonStyle(.borderedProminent)
                    .disabled(selectedSample == nil || workbench.selected.isEmpty)
            }
            Toggle("Apply sample defaults to selected datasets", isOn: $applyDefaults)
        }
    }

    private func saveSamples(link: Bool) {
        var values: [String: Any] = ["samples": samples.map { $0.value.values }]
        if link, let sample = samples.first(where: { $0.id == selectedSample }) {
            values["sample"] = sample.value.id
            values["override"] = applyDefaults
        }
        model.run("workbench_save_samples", values)
    }

    private func processingHistory(_ workbench: WorkbenchState) -> some View {
        ScrollView([.horizontal, .vertical]) {
            Text(workbench.history)
                .font(MDSTypography.code)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .topLeading)
                .padding(11)
        }
        .background(Color(nsColor: .textBackgroundColor))
    }

    private func submit(_ action: String, values: [String: Any] = [:]) {
        var request = values
        request["recipe"] = recipe
        model.run("workbench_\(action)", request)
    }

    private func loadRecipe() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [UTType(filenameExtension: "mdsr") ?? .data, .json]
        if panel.runModal() == .OK, let url = panel.url { model.run("workbench_load", ["path": url.path]) }
    }

    private func copy(_ rows: [WorkbenchRow]) {
        let headers = ["dataset", "sample", "method", "parameter", "value", "standard_error", "unit", "status", "conditions", "input_sha256"]
        let lines = ([headers] + rows.map(\.cells)).map { $0.joined(separator: "\t") }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(lines.joined(separator: "\n"), forType: .string)
    }
}

private struct SampleDraft: Identifiable {
    let id = UUID()
    var value: WorkbenchSample
}
