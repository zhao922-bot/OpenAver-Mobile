import 'package:flutter/painting.dart';

/// Same visible frame in the picker, on the wall and in the profile.
const actorPortraitRatio = 2 / 3;

class ActressProfile {
  const ActressProfile({
    this.grade = 1,
    this.latestAddedAt,
    this.additional = const {},
    required this.name,
    required this.aliases,
    this.suggestedAliases = const [],
    required this.birth,
    required this.age,
    required this.height,
    required this.cup,
    required this.bust,
    required this.waist,
    required this.hip,
    required this.hometown,
    required this.hobby,
    required this.photoUrl,
    required this.photoSource,
    required this.autoFocal,
    required this.cropMode,
    required this.isFavorite,
    required this.videoCount,
  });

  final int grade;
  final DateTime? latestAddedAt;
  final Map<String, String> additional;
  final String name;
  final List<String> aliases;
  final List<String> suggestedAliases;
  final String birth;
  final int? age;
  final String height;
  final String cup;
  final String bust;
  final String waist;
  final String hip;
  final String hometown;
  final String hobby;
  final String photoUrl;
  final String photoSource;
  final String autoFocal;
  final String cropMode;
  final bool isFavorite;
  final int videoCount;

  Alignment get focalAlignment {
    if (cropMode == 'default') return Alignment.center;
    final parts = autoFocal.split(',');
    if (parts.length != 2) return Alignment.topCenter;
    final x = double.tryParse(parts[0].trim());
    final y = double.tryParse(parts[1].trim());
    if (x == null || y == null || !x.isFinite || !y.isFinite) {
      return Alignment.topCenter;
    }
    return Alignment(
      (x.clamp(0.0, 1.0) * 2.0) - 1.0,
      (y.clamp(0.0, 1.0) * 2.0) - 1.0,
    );
  }

  static final _metric = RegExp(r'^(\d{2,3})(?:\.0+)?\s*(?:cm|公分|厘米|㎝)?$',caseSensitive:false);
  static final _cup = RegExp(r'^([A-Z])\s*(?:カップ|杯|CUP)?$');

  static int? centimeters(String raw,int low,int high) {
    final value = int.tryParse(_metric.firstMatch(raw.trim())?[1] ?? '');
    return value != null && value >= low && value <= high ? value : null;
  }

  static int? cupIndex(String raw) =>
      _cup.firstMatch(raw.trim().toUpperCase())?[1]?.codeUnitAt(0);

  String get measurementsText {
    final parts = [
      if (bust.isNotEmpty) 'B:$bust',
      if (waist.isNotEmpty) 'W:$waist',
      if (hip.isNotEmpty) 'H:$hip',
    ];
    return parts.join(' / ');
  }

  ActressProfile copyWith({
    int? grade,
    DateTime? latestAddedAt,
    String? name,
    List<String>? aliases,
    String? birth,
    int? age,
    String? height,
    String? cup,
    String? bust,
    String? waist,
    String? hip,
    String? hometown,
    String? hobby,
    String? photoUrl,
    String? photoSource,
    String? autoFocal,
    String? cropMode,
    bool? isFavorite,
    int? videoCount,
  }) {
    return ActressProfile(
      grade: grade ?? this.grade,
      latestAddedAt: latestAddedAt ?? this.latestAddedAt,
      additional: additional,
      name: name ?? this.name,
      aliases: aliases ?? this.aliases,
      suggestedAliases: suggestedAliases,
      birth: birth ?? this.birth,
      age: age ?? this.age,
      height: height ?? this.height,
      cup: cup ?? this.cup,
      bust: bust ?? this.bust,
      waist: waist ?? this.waist,
      hip: hip ?? this.hip,
      hometown: hometown ?? this.hometown,
      hobby: hobby ?? this.hobby,
      photoUrl: photoUrl ?? this.photoUrl,
      photoSource: photoSource ?? this.photoSource,
      autoFocal: autoFocal ?? this.autoFocal,
      cropMode: cropMode ?? this.cropMode,
      isFavorite: isFavorite ?? this.isFavorite,
      videoCount: videoCount ?? this.videoCount,
    );
  }

  factory ActressProfile.fromJson(Map<String, dynamic> json, {int fallbackVideoCount = 0}) {
    final rawAliases = (json['confirmed_aliases'] as List?) ?? (json['aliases'] as List?) ?? const [];
    final rawName = ((json['name'] ?? json['primary_name']) as String?) ?? '';
    final rawVideoCount = (json['video_count'] as num?)?.toInt();
    return ActressProfile(
      grade: (json['grade'] as num?)?.toInt() ?? 1,
      latestAddedAt: DateTime.tryParse(json['latest_added_at']?.toString() ?? ''),
      additional: {
        for (final key in ['name_en','nickname','agency','debut_work','blog_url','official_url'])
          if ((json[key]?.toString() ?? '').isNotEmpty) key: json[key].toString(),
      },
      name: rawName,
      aliases: rawAliases.map((e) => e.toString().trim()).where((e) => e.isNotEmpty).toList(),
      suggestedAliases: (json['suggested_aliases'] as List? ?? const []).whereType<String>().toList(),
      birth: (json['birth'] as String?) ?? '',
      age: (json['age'] as num?)?.toInt(),
      height: (json['height']?.toString() ?? '').replaceAll('null', ''),
      cup: (json['cup'] as String?) ?? '',
      bust: (json['bust']?.toString() ?? '').replaceAll('null', ''),
      waist: (json['waist']?.toString() ?? '').replaceAll('null', ''),
      hip: (json['hip']?.toString() ?? '').replaceAll('null', ''),
      hometown: (json['hometown'] as String?) ?? '',
      hobby: (json['hobby'] as String?) ?? '',
      photoUrl: (json['photo_url'] as String?) ?? '',
      photoSource: (json['photo_source'] as String?) ?? '',
      autoFocal: (json['auto_focal'] as String?) ?? '',
      cropMode: (json['crop_mode'] as String?) ?? 'auto',
      isFavorite: json.containsKey('is_favorite')
          ? json['is_favorite'] == true
          : json.containsKey('photo_source'),
      videoCount: (rawVideoCount != null && rawVideoCount > 0)
          ? rawVideoCount
          : fallbackVideoCount,
    );
  }
}

class PhotoCandidate {
  const PhotoCandidate({
    required this.id,
    required this.source,
    required this.thumbUrl,
    required this.fullUrl,
    this.pageUrl = '',
    this.collection = '',
    this.uncertain = false,
    this.videoPath,
  });

  final String id;
  final String source;
  final String thumbUrl;
  final String fullUrl;
  final String pageUrl;
  final String collection;
  final bool uncertain;
  final String? videoPath;

  factory PhotoCandidate.fromJson(Map<String, dynamic> json) {
    return PhotoCandidate(
      id: (json['id'] as String?) ?? '',
      source: (json['source'] as String?) ?? '',
      thumbUrl: (json['thumb_url'] as String?) ?? '',
      fullUrl: (json['full_url'] as String?) ?? '',
      pageUrl: (json['page_url'] as String?) ?? '',
      collection: (json['collection'] as String?) ?? '',
      uncertain: json['uncertain'] == true,
      videoPath: json['video_path'] as String?,
    );
  }
}
