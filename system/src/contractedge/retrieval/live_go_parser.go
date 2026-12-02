// Offline declaration ranges for the Live M2 tool. It parses stdin as source
// and does not load imports, run build directives, or access the worktree.
package main

import (
	"encoding/json"
	"go/ast"
	"go/parser"
	"go/token"
	"io"
	"os"
)

type sourceRange struct {
	Start int `json:"start_byte"`
	End   int `json:"end_byte"`
	First int `json:"start_line"`
	Last  int `json:"end_line"`
}

type declaration struct {
	Name     string `json:"symbol"`
	Kind     string `json:"kind"`
	Receiver string `json:"receiver,omitempty"`
	sourceRange
	OwnerType  string       `json:"owner_type,omitempty"`
	OwnerRange *sourceRange `json:"owner_range,omitempty"`
	OwnerAlias bool         `json:"owner_is_literal_alias,omitempty"`
	FieldForm  string       `json:"field_form,omitempty"`
	GroupSize  int          `json:"shared_field_count,omitempty"`
}

func typeName(expr ast.Expr, qualified bool) string {
	switch value := expr.(type) {
	case *ast.Ident:
		return value.Name
	case *ast.SelectorExpr:
		if qualified {
			return value.Sel.Name
		}
	case *ast.StarExpr:
		return typeName(value.X, qualified)
	case *ast.IndexExpr:
		return typeName(value.X, qualified)
	case *ast.IndexListExpr:
		return typeName(value.X, qualified)
	}
	return ""
}

func main() {
	const maxBytes = 1024 * 1024
	source, err := io.ReadAll(io.LimitReader(os.Stdin, maxBytes+1))
	if err != nil || len(source) > maxBytes {
		os.Exit(2)
	}
	files := token.NewFileSet()
	file, err := parser.ParseFile(files, "public.go", source, parser.SkipObjectResolution)
	if err != nil {
		os.Exit(3)
	}
	result := []declaration{}
	locate := func(node ast.Node) sourceRange {
		start, end := files.PositionFor(node.Pos(), false), files.PositionFor(node.End(), false)
		return sourceRange{start.Offset, end.Offset, start.Line, end.Line}
	}
	addFields := func(spec *ast.TypeSpec) {
		structure, ok := ast.Unparen(spec.Type).(*ast.StructType)
		if !ok {
			return // Naming or aliasing an existing type does not declare its fields here.
		}
		owner := locate(spec)
		for _, field := range structure.Fields.List {
			row := declaration{Kind: "field", sourceRange: locate(field), OwnerType: spec.Name.Name,
				OwnerRange: &owner, OwnerAlias: spec.Assign.IsValid(), FieldForm: "named", GroupSize: len(field.Names)}
			if len(field.Names) == 0 {
				row.Name = typeName(field.Type, true)
				row.FieldForm = "embedded"
				if row.Name != "" {
					result = append(result, row)
				}
				continue
			}
			for _, name := range field.Names {
				row.Name = name.Name
				result = append(result, row)
			}
		}
	}
	for _, item := range file.Decls {
		switch value := item.(type) {
		case *ast.FuncDecl:
			row := declaration{Name: value.Name.Name, Kind: "function", sourceRange: locate(value)}
			if value.Recv != nil && len(value.Recv.List) == 1 {
				row.Kind = "method"
				row.Receiver = typeName(value.Recv.List[0].Type, false)
			}
			result = append(result, row)
		case *ast.GenDecl:
			for _, spec := range value.Specs {
				switch binding := spec.(type) {
				case *ast.TypeSpec:
					result = append(result, declaration{Name: binding.Name.Name, Kind: "type", sourceRange: locate(value)})
					addFields(binding)
				case *ast.ValueSpec:
					kind := "variable"
					if value.Tok == token.CONST {
						kind = "constant"
					}
					for _, name := range binding.Names {
						result = append(result, declaration{Name: name.Name, Kind: kind, sourceRange: locate(value)})
					}
				}
			}
		}
	}
	output := struct {
		Version int           `json:"version"`
		Rows    []declaration `json:"declarations"`
	}{2, result}
	if err := json.NewEncoder(os.Stdout).Encode(output); err != nil {
		os.Exit(2)
	}
}
