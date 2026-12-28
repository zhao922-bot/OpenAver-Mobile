import 'package:flutter/material.dart';

import '../../core/app_theme.dart';
import '../../core/l10n.dart';

const _spectrum = [
  Color(0xffff5050),
  Color(0xffffde54),
  Color(0xff4dd884),
  Color(0xff37cedf),
  Color(0xff536eff),
  Color(0xffce63ff),
  Color(0xffff5050),
];

class AccentPicker extends StatelessWidget {
  const AccentPicker({
    super.key,
    required this.selected,
    required this.strings,
    required this.onChanged,
    this.defaultColor = const Color(0xffff8a4c),
  });

  final Color? selected;
  final AppStrings strings;
  final Color defaultColor;
  final ValueChanged<Color?> onChanged;

  static const _choices = <Color?>[
    null,
    Color(0xffedb742),
    Color(0xff30c496),
    Color(0xff38b8e0),
    Color(0xff638bff),
    Color(0xffa78bfa),
    Color(0xffef729b),
  ];

  Future<void> _choose(BuildContext context) async {
    final value = await showModalBottomSheet<Color>(
      context: context,
      backgroundColor: OpenAverPalette.of(context).surface,
      isScrollControlled: true,
      useSafeArea: true,
      constraints: const BoxConstraints(maxWidth: 500),
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(26)),
      ),
      builder: (_) => _CustomColorSheet(
        initial: selected ?? defaultColor,
        strings: strings,
      ),
    );
    if (context.mounted && value != null) onChanged(value);
  }

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    final custom = !_choices.contains(selected);
    final color = selected ?? defaultColor;
    final swatches = [
      for (var i = 0; i < _choices.length; i++)
        _Swatch(
          key: ValueKey('accent-$i'),
          label: i == 0 ? strings.accentDefault : accentHex(_choices[i]),
          selected: selected == _choices[i],
          color: _choices[i] ?? defaultColor,
          onTap: () => onChanged(_choices[i]),
        ),
      _Swatch(
        key: const ValueKey('accent-custom'),
        label: strings.accentCustom,
        selected: custom,
        color: custom ? selected : null,
        onTap: () => _choose(context),
      ),
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                strings.accentTitle,
                style: const TextStyle(fontWeight: FontWeight.w600),
              ),
            ),
            TextButton.icon(
              style: TextButton.styleFrom(
                padding: const EdgeInsets.symmetric(horizontal: 8),
                minimumSize: const Size(40, 40),
              ),
              onPressed: () => _choose(context),
              icon: Icon(
                Icons.colorize_rounded,
                size: 17,
                color: palette.accent,
              ),
              label: Text(
                accentHex(color),
                style: const TextStyle(letterSpacing: .4, fontSize: 13),
              ),
            ),
          ],
        ),
        LayoutBuilder(
          builder: (_, size) {
            final cols = size.maxWidth >= 8 * 38 ? 8 : 4;
            return Wrap(
              children: [
                for (final swatch in swatches)
                  SizedBox(
                    width: size.maxWidth / cols,
                    height: 46,
                    child: swatch,
                  ),
              ],
            );
          },
        ),
      ],
    );
  }
}

class _Swatch extends StatelessWidget {
  const _Swatch({
    super.key,
    required this.label,
    required this.selected,
    required this.color,
    required this.onTap,
  });
  final String label;
  final bool selected;
  final Color? color;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final c = color;
    final palette = OpenAverPalette.of(context);
    return Semantics(
      label: label,
      button: true,
      selected: selected,
      child: Tooltip(
        message: label,
        excludeFromSemantics: true,
        child: InkResponse(
          onTap: onTap,
          radius: 22,
          child: Center(
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 150),
              width: 37,
              height: 37,
              padding: const EdgeInsets.all(2.3),
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                border: Border.all(
                  width: 1.7,
                  color: selected ? palette.accent : Colors.transparent,
                ),
              ),
              child: DecoratedBox(
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: c,
                  border: Border.all(color: palette.stroke),
                  gradient: c == null
                      ? const SweepGradient(colors: _spectrum)
                      : null,
                ),
                child: c == null
                    ? const Center(
                        child: Icon(
                          Icons.add_rounded,
                          size: 20,
                          color: Colors.white,
                        ),
                      )
                    : selected
                    ? Icon(Icons.check_rounded, size: 19, color: inkOn(c))
                    : null,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _CustomColorSheet extends StatefulWidget {
  const _CustomColorSheet({required this.initial, required this.strings});
  final Color initial;
  final AppStrings strings;
  @override
  State<_CustomColorSheet> createState() => _CustomColorSheetState();
}

class _CustomColorSheetState extends State<_CustomColorSheet> {
  late Color _current = widget.initial;
  late HSVColor _hsv = HSVColor.fromColor(_current);
  late final TextEditingController _hex = TextEditingController(
    text: accentHex(_current),
  );
  bool _invalid = false;

  void _update(HSVColor hsv) {
    setState(() {
      _hsv = hsv;
      _current = hsv.toColor();
      _invalid = false;
      final value = accentHex(_current);
      _hex.value = TextEditingValue(
        text: value,
        selection: TextSelection.collapsed(offset: value.length),
      );
    });
  }

  void _input(String text) {
    final next = parseAccent(text);
    setState(() {
      _invalid = next == null;
      if (next != null) {
        _current = next;
        final hsv = HSVColor.fromColor(next);
        _hsv = hsv.saturation == 0 ? hsv.withHue(_hsv.hue) : hsv;
      }
    });
  }

  @override
  void dispose() {
    _hex.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final palette = OpenAverPalette.of(context);
    final tone = readableAccent(_current, palette.surfaceHigh);
    final hue = HSVColor.fromAHSV(1, _hsv.hue, 1, 1).toColor();
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: SafeArea(
        top: false,
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(22, 10, 22, 22),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Center(
                child: Container(
                  width: 38,
                  height: 4,
                  decoration: BoxDecoration(
                    color: palette.stroke,
                    borderRadius: BorderRadius.circular(2),
                  ),
                ),
              ),
              const SizedBox(height: 18),
              Row(
                children: [
                  Icon(Icons.palette_outlined, color: tone),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      s.accentCustom,
                      style: TextStyle(
                        fontWeight: FontWeight.w700,
                        fontSize: 19,
                        color: palette.textPrimary,
                      ),
                    ),
                  ),
                  Icon(Icons.grid_view_rounded, color: tone),
                  const SizedBox(width: 12),
                  Icon(Icons.play_circle_fill_rounded, color: tone),
                ],
              ),
              const SizedBox(height: 20),
              LayoutBuilder(
                builder: (_, constraints) {
                  final width = constraints.maxWidth;
                  final height = (width * .56).clamp(130.0, 215.0);
                  void pick(Offset pos) => _update(
                    _hsv
                        .withSaturation((pos.dx / width).clamp(0.0, 1.0))
                        .withValue((1 - pos.dy / height).clamp(0.0, 1.0)),
                  );
                  return Semantics(
                    label: s.accentTone,
                    value: accentHex(_current),
                    child: GestureDetector(
                      key: const ValueKey('accent-plane'),
                      behavior: HitTestBehavior.opaque,
                      onPanDown: (d) => pick(d.localPosition),
                      onPanUpdate: (d) => pick(d.localPosition),
                      child: SizedBox(
                        height: height,
                        child: Stack(
                          clipBehavior: Clip.none,
                          children: [
                            Positioned.fill(
                              child: ClipRRect(
                                borderRadius: BorderRadius.circular(14),
                                child: DecoratedBox(
                                  decoration: BoxDecoration(
                                    gradient: LinearGradient(
                                      colors: [Colors.white, hue],
                                    ),
                                  ),
                                  child: const DecoratedBox(
                                    decoration: BoxDecoration(
                                      gradient: LinearGradient(
                                        begin: Alignment.topCenter,
                                        end: Alignment.bottomCenter,
                                        colors: [
                                          Colors.transparent,
                                          Colors.black,
                                        ],
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                            Positioned(
                              left: _hsv.saturation * width - 10,
                              top: (1 - _hsv.value) * height - 10,
                              child: IgnorePointer(
                                child: Container(
                                  width: 20,
                                  height: 20,
                                  decoration: BoxDecoration(
                                    shape: BoxShape.circle,
                                    color: _current,
                                    border: Border.all(
                                      color: Colors.white,
                                      width: 3,
                                    ),
                                    boxShadow: const [
                                      BoxShadow(
                                        color: Colors.black54,
                                        blurRadius: 5,
                                      ),
                                    ],
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  );
                },
              ),
              const SizedBox(height: 8),
              Semantics(
                label: s.accentHue,
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    Container(
                      height: 12,
                      margin: const EdgeInsets.symmetric(horizontal: 12),
                      decoration: BoxDecoration(
                        borderRadius: BorderRadius.circular(8),
                        gradient: const LinearGradient(
                          colors: [
                            Color(0xffff0000),
                            Color(0xffffff00),
                            Color(0xff00ff00),
                            Color(0xff00ffff),
                            Color(0xff0000ff),
                            Color(0xffff00ff),
                            Color(0xffff0000),
                          ],
                        ),
                      ),
                    ),
                    Slider(
                      value: _hsv.hue,
                      max: 360,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 16,
                      ),
                      activeColor: Colors.transparent,
                      inactiveColor: Colors.transparent,
                      thumbColor: Colors.white,
                      onChanged: (value) => _update(_hsv.withHue(value)),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 6),
              Row(
                children: [
                  Container(
                    width: 50,
                    height: 50,
                    decoration: BoxDecoration(
                      color: _current,
                      borderRadius: BorderRadius.circular(14),
                      border: Border.all(color: palette.stroke),
                    ),
                    child: Icon(Icons.check_rounded, color: inkOn(_current)),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: TextField(
                      controller: _hex,
                      cursorColor: tone,
                      autocorrect: false,
                      enableSuggestions: false,
                      textCapitalization: TextCapitalization.characters,
                      onChanged: _input,
                      decoration: InputDecoration(
                        labelText: 'HEX',
                        floatingLabelStyle: TextStyle(
                          color: _invalid ? palette.danger : tone,
                        ),
                        focusedBorder: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                          borderSide: BorderSide(color: tone, width: 1.5),
                        ),
                        errorText: _invalid ? s.accentInvalid : null,
                        errorMaxLines: 2,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 18),
              Row(
                children: [
                  Expanded(
                    child: TextButton(
                      style: TextButton.styleFrom(foregroundColor: tone),
                      onPressed: () => Navigator.pop(context),
                      child: Text(s.cancel),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: FilledButton(
                      style: FilledButton.styleFrom(
                        backgroundColor: _current,
                        foregroundColor: inkOn(_current),
                        side: BorderSide(color: palette.stroke),
                      ),
                      onPressed: _invalid
                          ? null
                          : () => Navigator.pop(context, _current),
                      child: Text(s.apply),
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}
